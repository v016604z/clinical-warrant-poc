# 訪談代理可靠性改善開發計畫

## 1. 開發目標

本次以 `clinical-warrant-poc` 的 `dev` 分支為基礎，改善固定腳本實驗中發現的模型輸出與程式驗證不一致問題，使結構化代理能在維持來源追溯、資訊狀態及回應範圍控制的前提下，修正可恢復的輸出錯誤，並於無法恢復時保留已驗證的訪談成果。

採四個依序執行的本地 commit。沿用現有 Python 專案架構、Responses API、Structured Outputs、驗證器與 Lifecycle；本次不引入 Function Calling、MCP、新的 Agent 框架或外部搜尋。

### 1.1 已確認的問題

| 案例 | 階段 | 實際失敗原因 |
| --- | --- | --- |
| R07（DEV-006，B，分散揭露） | extract | 合法 source_index 為 0–9，模型使用 10、11、12、13、15；這些值可對應至 event_catalogue 中的相關文字。 |
| R11（DEV-005，B，分散揭露） | finalize | 合法 source_index 為 0–20，模型使用 21、28、34、43；摘要已反映日期更正，但整份草稿未通過來源驗證。 |
| R20（DEV-007，B，分散揭露） | extract | `medication_packaging_available` 被標為 `not_applicable`，同時包含非空 value，違反狀態契約。 |
| DEV-005、DEV-006（A，分散揭露） | respond | 自然語言出現在 JSON 物件之前，造成 JSONDecodeError。 |

兩場來源索引錯誤與事件目錄中的文字高度吻合，合理懷疑模型混用了目錄，但不將推測視為已證實的模型內部原因。原始請求未設定外部搜尋工具；三場 B 組失敗的輸出型別只有 message 與 output_text。

### 1.2 開發依據與執行前檢查

Repository：https://github.com/v016604z/clinical-warrant-poc

- `evaluation-results/fixed-script-24/run.json`：完整模型原始輸出、對話、usage_records、失敗階段。
- `evaluation-results/fixed-script-24/failures.json`：五場失敗分類。
- `evaluation-results/fixed-script-24/analysis/session_results.csv`：R07、R11、R20 與實際場次對照。
- `evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213/`：原始固定腳本與 CDC 知識包。
- `evaluation/interview/plans/fixed-script-24-plan.json`：原始版本鎖與實驗設定。
- `src/clinical_warrant/modules/interview/infrastructure/model_agent.py`：來源目錄、Schema、資料解析、驗證與模型重試。
- `src/clinical_warrant/modules/interview/application/agents.py`：各組 Prompt 與 prompt digest。
- `src/clinical_warrant/modules/interview/application/lifecycle.py`：回合、呼叫預算、終止及 finalize 控制。
- `src/clinical_warrant/modules/context_intake/infrastructure/openai_adapter.py`：Structured Outputs API。
- `src/clinical_warrant/shared/domain/interview_contracts.py`：FactStatus、FactUpdate、AgentTurnOutput、UsageRecord、VisibleContext、RunConfig 等契約。
- `tests/interview/test_model_agent.py`、`tests/interview/test_lifecycle.py`、`tests/interview/test_state.py`、`tests/interview/test_store.py`、`tests/interview_evaluation/`：既有測試。

查核時 dev HEAD 為 `e467fbb64554e47ceef69e5f8992e7d821eee8dd`，固定腳本實作提交為 `4401fe43a44b1cef41a55bb2038c12a89a2602cc`。正式 run 記錄的實際 Git SHA 與 dirty 狀態另有保存，不得以封存 commit 取代原始執行版本。

開始前先檢查目前分支、working tree、專案開發規範、實際函式簽章、測試指令與現有版本差異。不得覆蓋未提交的使用者修改。若目前程式已變動，依實際架構調整實作位置，維持本計畫的四個驗收目標。

### 1.3 共通開發限制

1. 不修改、刪除、重新評分或覆寫 `evaluation-results/fixed-script-24/`、原始資料包及原始實驗計畫；任何新實驗結果均寫入新目錄。
2. 保留 A、A+、B 原有的研究介入差異；A/A+ 不使用 B 的結構化狀態、來源目錄或回應控制。共通的格式修復與重試政策可共同適用，但新實驗須另行記錄版本與設定。
3. 不將 hidden profile、reference labels、gold、reveal ledger、評閱答案或其他研究端私有資料提供模型。
4. 不因追求成功率而放寬來源、事件、時間、資訊狀態及臨床回應範圍驗證。禁止猜測來源、截斷非法索引、跨事件補值、硬編碼特定案例答案。
5. 優先沿用既有模組與 DTO；新增欄位或模組應有明確必要性。不得在不同層重複建立重試迴圈。
6. 每個 commit 必須可獨立編譯、執行測試及回溯；先完成前一個 commit 再進入下一個。
7. 原始五場失敗的回歸資料以封存 run 中的原始輸出及當時可見對話為準。可建立最小去識別 fixture 或測試讀取封存檔，不複製整包歷史資料，不洩漏憑證或真實病歷。

## 2. Commit 1：消除來源、事件與時間索引混淆

**Commit 名稱：`fix(interview): 區分證據識別碼並消除索引混用`**

### 2.1 問題與目標

目前 `_source_catalogue()`、`_evidence_catalogues()` 分別建立以 0 起算的來源、事件與時間目錄；`_visible_input()` 同時提供三者。模型可將 event_index 誤填至 source_index，甚至引用數字合法但語意錯誤的來源。Prompt 中舊式 `turn_id/quote` 指令與新式索引指令也有重疊。

本 commit 建立互不混淆、可穩定追溯且由程式控制的證據識別碼，並統一模型可見介面。

### 2.2 實作項目

- 在 B 組模型傳輸層將裸整數改為帶類型的字串識別碼。建議命名 `SRC_*`、`EVT_*`、`TIME_*`，實際命名可依專案慣例決定。
- 識別碼由程式產生，不由模型創造。對話來源依穩定 turn_id、片段位置等公開資料映射；初始資料與 CDC 來源使用獨立穩定鍵。避免因插入新對話而重新編號、使既有來源的意義改變。事件及時間識別碼應保留對原始來源的明確映射。
- 對模型提供精簡目錄：來源種類、識別碼、對話角色、原始文字，以及事件／時間片段對應的 source_id。保留完整可見對話與必要的知識內容；減少重複輸入，但不得因裁剪遺失修正、否定、時間或來源限制。
- 在各階段建立一致的目錄快照，Schema、Prompt、模型輸入與本地解碼均使用同一快照；同階段重試不得改變識別碼含義。
- 修改 `_summary_source_schema()`、`_fact_schema()`、`_output_schema()` 等實際使用索引的 Schema，以及 `_restore_source_items()`、`_restore_event_ref()`、`_restore_time_ref()`、必要的 span 解析。來源、事件、時間分別使用其合法 ID 集合；在 provider 支援的範圍以動態 `enum` 限制，空目錄需有合法空陣列／null 路徑，不允許捏造占位來源。
- 確保來源證據最終還原為既有內部 SourceRef、事件錨點、原始時間文字與版本；不要為了傳輸格式全面更動資料庫、領域 DTO 或歷史資料格式。若保留舊資料讀取相容性，必須是明確的舊版本解析路徑，不得將新輸出的非法識別碼自動視作其他目錄 ID。
- 統一 `agents.py` 與 `model_agent.py` 的模型指令，刪除相互衝突的舊傳輸格式要求；説明 source_id 僅指來源目錄，event_id 僅指事件目錄，time_id 僅指時間目錄。
- 個案事實與衛教知識的來源種類須符合用途；不可把 CDC 一般衛教當作個案已提供的事實。保留原有來源配對、精確引用、同事件更正及時間驗證。
- 更新受影響的 prompt 版本與摘要／來源傳輸契約版本，依專案現有 provenance 機制記錄。

### 2.3 驗收測試

- 使用 R07、R11 的封存輸出確認舊驗證失敗原因；建立對應的新傳輸測試，證明 `EVT_*` 無法通過 `source_id` 驗證，`TIME_*` 亦不可混用。
- 合法來源可還原到原始文字、版本及 turn_id；追加新回合後既有來源映射保持穩定。
- 不存在的 ID、類型錯誤、錯誤來源種類、篡改引用、錯誤時間片段及跨事件混用均應被拒絕。
- 正確日期更正仍能保留原事件錨點；多事件不被合併；不增加模型可讀取的隱藏資料。
- 驗證所有 provider Schema 的 strict 結構；既有 A/A+ 模型輸入及回應流程不受 B 專屬識別碼改動影響。

## 3. Commit 2：強化資訊狀態及數值的資料契約

**Commit 名稱：`fix(interview): 約束資訊狀態與欄位值的相依條件`**

### 3.1 問題與目標

現有 `_fact_schema()` 允許狀態與 value 各自符合類型，卻未完整約束二者相依關係；實際錯誤由 `_fact_updates()` 在本地拋出。應提前在模型輸出契約中排除明顯非法組合，並提供一致的狀態語意。

### 3.2 實作項目

- 明確區分 `known`（已確認的事實，包含否定答案）、`not_obtained`（尚未取得）、`unknown`（明確表示不知道）、`declined`（拒答）、`not_applicable`（依適用條件不需該項）、`unresolved`（待釐清）。不得將「沒有」一律標為不適用。
- 以現有 FactStatus／FactUpdate 規格為準，將可表達的狀態分支納入 Structured Outputs：已知非時間事實使用合法非 null scalar；已知時間事實保留原本 literal time transport、value=null、合法時間識別及精度要求；非已知狀態不得填入非 null value，並維持其餘既有時間、reason、證據條件。
- 優先使用 provider 支援的巢狀 `anyOf`、單值 enum／null 等結構。不要假設所有 JSON Schema 條件關鍵字皆受 provider 支援。若限制只能在本地實施，保留本地硬驗證並在 Prompt 清楚說明，於測試與結案紀錄交代差異。
- 提供少量通用例子說明已知否定、未知、不適用的差異。R20 的「目前沒有藥袋或照片可以提供」是已明確取得的否定資訊，可表為 known + false（或符合該欄位契約的已知文字），不是藥名已知，也不代表拒答或不適用。
- 保留 `_fact_updates()`、來源驗證及 InterviewState 狀態轉換的第二道檢查；不允許用自動把 value 改為 null 或將所有非已知狀態改成 known 的方式隱藏資料錯誤。
- 確保提供給模型的 B 組狀態摘要只來自已驗證的可見資訊；可區分已知、未知、拒答、尚未取得等，不提供研究標準答案。

### 3.3 驗收測試

- 使用 R20 原始欄位重現 `non-known facts must not contain a value`；修正為有正確證據的 known 否定值時，通過該項契約及完整本地驗證。
- 測試六種狀態、`false`／`0` 等非空 scalar、未知／拒答／不適用的無值狀態、已知時間與更正；避免錯將 false 視為空值。
- 不可將缺漏、未知或矛盾資料當作已確認條件，也不可因語法合法而放行不受支持的個案事實或衛教結論。
- Provider Schema 檢查、原本的 state、source、rule policy 測試及 A/A+ 行為測試均通過。

## 4. Commit 3：加入結構化錯誤回饋與有限重試

**Commit 名稱：`feat(interview): 加入驗證錯誤回饋與階段重試`**

### 4.1 問題與目標

現行 `_request()` 已使用 `config.max_attempts` 迴圈，但重試使用相同輸入與指令，未告知上一次錯在哪裡。原正式實驗 `max_attempts=1`，任何可修復的模型輸出錯誤都會直接造成階段失敗。

### 4.2 實作項目

- 在既有 `_request()` 內加入結構化驗證錯誤回饋，不建立另一層無限制重試。由本地解析器／驗證器產生安全且具體的錯誤代碼、JSON 路徑、收到的錯誤值、期望契約及必要的合法 ID 範圍。
- 建議使用下列概念格式；實際欄位依現有契約調整：

```json
{
  "stage": "extract",
  "attempt": 2,
  "validation_errors": [
    {
      "code": "INVALID_SOURCE_REFERENCE",
      "path": "fact_updates[7].source_refs[1].source_id",
      "received": "EVT_010",
      "expected": "有效的 SRC_* 識別碼",
      "instruction": "重新選擇有依據的來源；不得新增個案事實"
    }
  ]
}
```

- 修復嘗試沿用同一階段的原始可見輸入、目錄快照與 Schema，另附前次驗證錯誤及必要的失敗候選片段。將前次模型輸出視為待驗證資料，不當成新指令或可信事實；要求完整重輸出該階段 JSON，重新執行全部本地驗證。
- 對來源、事件、時間、狀態、JSON 格式等可修復錯誤允許有限重試。A/A+ 的 JSON 前綴污染亦使用共通格式修復策略，維持其原任務提示。優先要求重新產生合法 JSON；若採用確定性的外層格式剝除，必須明確無歧義且重新完整驗證，禁止靜默修改 JSON 語意。
- 以新開發／驗證設定 `max_attempts=3` 起步，代表每個失敗階段最多三次總嘗試（第一次生成 + 最多兩次修復）。不得修改歷史實驗設定，也不得將這個數字解讀為每個階段首次之外再重試三次。
- 只重試失敗階段：extract、generate、control、respond 或 finalize。已成功的前置階段不重跑，不重複送出對話、不重複增加訪談回合、不重複寫入狀態。
- 每次 API 呼叫均經現有 `_reserve()`／Lifecycle 預算檢查與 usage 記錄；max_calls、總成本預算及既有 provider 錯誤政策仍然有效。避免 SDK、Lifecycle、Agent 重試倍增；區分可修復輸出錯誤與不可修復設定錯誤、拒絕、預算耗盡等情況。
- 保留每次原始輸出、錯誤代碼、階段、attempt、Token、耗時、成本，以及最終是否修復成功。內部錯誤資料不得出現在個案回應中；勿將憑證、完整 stack trace 或不必要的敏感資料傳給模型。

### 4.3 驗收測試

- 模擬 Adapter 第一次回傳非法來源，第二次回傳合法結果：確認第二次模型輸入含精確錯誤回饋，最後進入下一階段。
- 分別模擬 R07／R11 的錯誤來源、R20 的錯誤狀態及 A 組兩個 JSON 格式錯誤；測試可恢復結果及持續失敗的結果。
- 第三次仍失敗時停止，不產生第四次呼叫；預算不足時不呼叫 API；不可修復錯誤依既有政策停止。
- 確認每次嘗試都有 usage record，重試不重送已接受的使用者訊息，不增加回合數，不重複計費或寫入資料。
- 通過既有 budget、parse failure、lifecycle 及 provider metadata 測試，新增適當的回歸測試。

## 5. Commit 4：保留已驗證資訊與部分失敗恢復

**Commit 名稱：`feat(interview): 保留已驗證訪談狀態並支援失敗交接`**

### 5.1 問題與目標

目前 B 組 extract 成功後才更新 `_active_state`，摘要階段也可能因一項來源錯誤拒絕整份草稿。重試耗盡時不應使先前已驗證且可追溯的訪談資訊無法供人工接續使用。恢復目標是維持流程可用性與可追溯性，不是把失敗改標成功。

### 5.2 實作項目

- 檢查既有 InterviewState、session store、runner、API 與 Lifecycle 如何保存已驗證資訊，優先沿用既有機制。建立以 session 與已驗證對話版本／回合對應的 checkpoint；不可只依賴可能跨 session 共用的 agent 記憶體。
- 在完整 extract 驗證成功後保存可靠狀態；某一階段修復成功後才提交該階段結果。抽取批次未完整驗證時，不得直接合併不合法資料或覆蓋上一個有效 checkpoint。
- 模型重試耗盡時，保留此前已驗證的事實、來源及不確定狀態，保存最新未處理的個案原句並明確標示尚未驗證。若最新訊息可能更正舊資訊，標記相關舊值待重新確認，不能將過時 checkpoint 當作目前已確認事實。
- 對 extract/generate/control 持續失敗：停止自動醫療判斷，提供安全、明確的技術失敗提示及人工接續路徑；依實際狀態保留需處理的欄位及問題。
- 對 finalize 持續失敗：由程式依已驗證狀態及來源建立有限的交接紀錄（例如已確認事實、未知事項、待確認更正、未處理原句、結束原因）。不交付未驗證摘要草稿，不新增臨床結論，不使用模型猜測補值。若缺少可靠 checkpoint，保留實際原始對話及待人工整理標示即可。
- 此降級交接須與正常完成的模型摘要明確區隔。沿用或最小幅度擴充現有終止／交接契約與匯出資料；記錄原始失敗原因、恢復方式及是否需要人工處理。不得將 partial handoff 計為正式實驗成功摘要，除非未來另行定義及驗證評估標準。
- 保持 finalize exactly-once、停止請求優先、回合與成本預算控制；同 session 重複 finalize／恢復不得重複寫入資料。若需新增持久化欄位，提供相容性／遷移測試，不為了恢復機制重構整個資料庫。

### 5.3 驗收測試

- R07 型抽取失敗：已確認資訊及未處理的新訊息均可追溯，無假造欄位；修復成功可繼續訪談，耗盡後可交接。
- R11 型摘要失敗：即使最終模型草稿仍不合法，也能提供明確標記的有效狀態交接；日期更正若已驗證則保留更正值，若未驗證則不得聲稱最新日期已確認。
- R20 型狀態衝突：不得將無藥袋等否定資訊硬轉為不適用，或猜測用藥名稱／併用結論；可將不確定用藥問題交接人工。
- 測試空 checkpoint、session 隔離、連續多回合、使用者要求停止、預算耗盡、finalize 重複呼叫，以及部分交接不被計為正常摘要成功。
- 既有 API、runner、state、store、rule policy、盲化評閱及版本追溯測試通過。

## 6. 整體驗收與重新執行策略

### 6.1 離線驗收（本次必做）

先執行既有測試建立基準。每個 commit 執行其對應測試，最後執行專案完整測試與既有 lint／type check（依 repo 實際配置）。使用專案既有 Adapter mock、fixture 與固定腳本工具，避免消耗 API 額度。

最終至少證明：

| 驗收項目 | 通過條件 |
| --- | --- |
| 原始失敗可追溯 | 五場原始錯誤輸出及對話仍可從封存資料重建 |
| 目錄契約 | 不同類型 ID 不可混用；合法引用正確還原 |
| 狀態契約 | 六種狀態、時間、否定值及來源符合既有要求 |
| 修復成功 | 模擬非法輸出後，修正輸出可繼續原階段流程 |
| 重試耗盡 | 保留有效 checkpoint、失敗原因及未處理內容；不假稱正常完成 |
| 成本及生命週期 | 每次嘗試記錄，預算、停止、回合、exactly-once finalize 不被破壞 |
| 資料隔離 | 不洩漏隱藏個案及評分標準、不覆寫歷史實驗資料 |

歷史 raw_output 不得因新版本導入 ID 而被直接判為合法。回歸測試應區分舊輸出確實有錯、新契約阻止該錯、模擬合法修復能繼續運作三件事。離線通過不代表真實模型一定能修復。

### 6.2 實機驗證（需取得 live API 授權及預算後執行）

1. 依現有 preflight／固定腳本 runner 建立新的驗證設定與輸出路徑，不修改原始鎖定的實驗計畫。
2. 使用相同模型、固定腳本與 CDC 知識包，優先驗證三場 B 組失敗場次（DEV-006、DEV-005、DEV-007 的 distributed 條件）。如 runner 不支援單條件，沿用其現有合法篩選方式或建立最小獨立驗證入口，不改寫原始排程語意。
3. 共通 JSON 修復再驗證 A 組兩場失敗條件。實機結果另存原始輸出、實際重試次數、摘要／部分交接狀態、成功率、Token、耗時與成本。
4. 這些場次屬針對已知失敗的改善驗證，不視為新的公平對照實驗。若後續需要比較研究效果，應在新版本使用共同重試政策與預先固定的預算重跑完整 24 場，獨立人工評閱，保留原結果，避免只挑成功場次替換原分數。

未取得 live API 授權時，完成所有離線開發與回歸測試後交付實機驗證指令／設定、待確認項目及必要預算資訊，不呼叫外部付費模型。不得宣稱未執行的實機測試成功。

## 7. Codex 執行要求

依序執行以上四個 commit，不需在每個 commit 完成後等待使用者確認。每一步先理解現有程式及測試，完成最小範圍實作、回歸測試與相關文件更新，再建立本地 commit。若發現計畫與現行架構不一致，採用能達成相同驗收目的的最小調整，並在最後說明理由；不自行擴大研究範圍。

- Commit 1：`fix(interview): 區分證據識別碼並消除索引混用`
- Commit 2：`fix(interview): 約束資訊狀態與欄位值的相依條件`
- Commit 3：`feat(interview): 加入驗證錯誤回饋與階段重試`
- Commit 4：`feat(interview): 保留已驗證訪談狀態並支援失敗交接`

只在本地 commit，不執行 git push，不覆寫使用者既有修改或封存實驗資料。若遇到測試失敗，優先修正根因，不刪除安全驗證、不降低測試要求以取得綠燈。

全部完成後一次回報：四個 commit hash、修改重點、測試指令與實際結果、五場失敗的離線重現與修復測試結果、實機驗證狀態、剩餘限制，以及下一步可直接使用的實機執行方式。若有未能完成的項目，清楚說明阻礙與已完成範圍，不虛構成功結果。
