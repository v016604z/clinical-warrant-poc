# Clinical Warrant PoC：HIV 空窗期個案資訊充分性對照實驗計畫

版本：v1.0｜日期：2026-12-05

專案：`v016604z/clinical-warrant-poc`｜開發分支：`dev`

## 1. 研究目標與限縮範圍

本次只驗證一件事：在使用相同 LLM、相同醫療參考規則及相同使用者情境下，加入既有 14 類問題分類、Category JSON、結構化資訊擷取及 Case Sufficiency 判定，是否能提升判斷正確性、降低資訊不足時的貿然回答，並避免資訊已足夠時的不必要補問。

研究定位為 Clinical Warrant 中 Case Sufficiency（個案資訊充分性）的初步概念驗證，不是完整 Clinical Warrant 或臨床診斷系統。

| 項目 | 本次範圍 |
|---|---|
| 問題類別 | 保留 14 類分類器，只測試 `window_period` |
| 判定目標 | 是否達到或超過 HIV 檢驗的一般空窗期上限 |
| 實驗組別 | Standard Agent、Case Sufficiency Agent |
| 資訊情境 | Complete、Incomplete-Determinable、Incomplete-Undeterminable |
| 資料集 | 12 筆合成情境，每類 4 筆 |
| 對話 | 允許補問，最多 3 個 assistant 回合 |
| 標準答案 | 依公開 CDC 規則建立三態標籤，獨立程式驗算 |
| RAG | 不使用 |
| 初次實驗 | 12 × 2 = 24 場對話；流程驗證後可重複 3 次，共 72 場 |

研究假設（不是程式驗收門檻）：實驗組相較對照組具有較高第一輪判斷正確率、較低貿然回答率及較低不必要補問率。無差異或實驗組較差亦須如實報告。

**本次不做：** RAG、向量索引、多來源檢索、其他 13 類的充分性規則、任意欄位權重、額外模型訓練、LLM-as-a-Judge、複雜 Patient Agent、新資料庫、GUI、部署、真實病患評估與完整醫療回答品質評分。不使用 HIVMedQA 作為本任務的個案標準答案。

## 2. 既有功能與沿用原則

先檢查 `git status`、分支、HEAD、既有 README、程式碼及測試。本計畫依 2026-12-05 檢視的 `dev`（`7048a08`）整理，若介面已變更，以目前程式碼為準。

| 現有元件 | 使用方式 |
|---|---|
| `src/clinical_warrant/modules/context_intake/application/classifier.py` | 沿用 14 類 Sentence Transformer 分類器，記錄相似度及門檻 |
| `src/clinical_warrant/data/context_intake/categories/window_period.json` | 沿用 Category Registry 與現有欄位 |
| `modules/context_intake/infrastructure/openai_extractor.py` | 沿用 OpenAI 欄位選取、結構化擷取及原文依據驗證 |
| `modules/context_intake/application/extraction.py` | 沿用 `ExtractionRequest` 與型別、回應解析 |
| `modules/context_intake/infrastructure/openai_adapter.py` | 沿用 Responses API、JSON Schema、模型設定及 metadata |
| Context Intake、SQLite | 保留既有功能，不新增 DB 或 migration；PoC 僅需獨立的單個案回合狀態 |
| 早期四類 Warrant、KB Pipeline | 保持相容，本次不修改其行為 |

現有 `window_period.json` 包含 `exposure_datetime`、`test_date`、`test_method`、`test_result`、`further_exposure_after_test`、`antiretroviral_use` 六個欄位。

本次不需要重做 JSON 或分類器。新增薄層 PoC 模組，優先沿用既有公開 API。若原 Context Intake service 的 pending question 機制會強制補問，PoC 可直接沿用既有分類、Registry、Extractor 與解析器，在薄層維護累積個案欄位，避免為了單一實驗重構整套系統。既有 extractor 建議的補問不能覆蓋新 policy 的停止條件。SQLite 持久化不是本次比較變數，不強制接入實驗 runner，也不影響既有 SQLite 功能。

## 3. 固定參考規則與判定機制

### 3.1 統一任務

使用者詢問：以本實驗採用的 CDC 一般 HIV 檢驗空窗期上限為準，指定暴露事件到檢驗日期的間隔是否已達到或超過該檢驗方式的上限？

所有案例均為合成情境，假設只有一次可能暴露、沒有其他暴露，且沒有 PEP、PrEP、ART 等抗反轉錄病毒藥物干擾。兩組都明確取得這些共同前提，不再詢問它們。本任務只比較天數及上限，**不判斷是否感染 HIV 或是否可以排除感染**，不可把前提套用到任意真實使用者。

### 3.2 固定 CDC 規則

| 正規值 | 檢驗方式 | 一般偵測範圍（天） | 上限（天） |
|---|---|---:|---:|
| `nat` | 核酸檢驗（NAT） | 10–33 | 33 |
| `lab_ag_ab` | 靜脈血實驗室抗原／抗體檢驗 | 18–45 | 45 |
| `rapid_ag_ab` | 指尖血快速抗原／抗體檢驗 | 18–90 | 90 |
| `antibody` | 抗體檢驗 | 23–90 | 90 |

來源（2026-12-05 核對）：
- CDC, Getting Tested for HIV：<https://www.cdc.gov/hiv/testing/index.html>
- CDC, HIV Testing（抗反轉錄病毒藥物影響的適用前提）：<https://www.cdc.gov/hivpartners/php/hiv-testing/>

將規則、來源 URL、核對日期及適用前提固定於 `evaluation/window_period_poc/reference_rules.json`。兩組收到相同文字化規則，不動態檢索。使用 `>=` 作為本研究明確的判定邊界，即「達到或超過」而非嚴格大於；一般偵測範圍不代表感染排除保證。

### 3.3 統一三態標籤

| 標籤 | 意義 |
|---|---|
| `met` | 已確定達到或超過上限 |
| `not_met` | 已確定未達到上限 |
| `undetermined` | 目前資訊不足，可能得出不同結論 |

### 3.4 Case Sufficiency policy

本次不設計權重，也不要求填滿所有 JSON 欄位。核心是判斷**所有符合已知資訊的可能補全，是否都導向相同結論**。

令 `d = (test_date - exposure_datetime).days`。實驗資料使用明確 ISO 日期 `YYYY-MM-DD`，以最小成本沿用既有 string 欄位；不實作複雜日期 NLP。

| 已知資訊 | 判定方式 |
|---|---|
| 日期、方法皆已知 | `d >= upper_bound[method]` 則 `met`，否則 `not_met` |
| 日期已知、方法未知，`d >= 90` | 所有方法皆已達上限，`met`，直接回答 |
| 日期已知、方法未知，`d < 33` | 所有方法皆未達上限，`not_met`，直接回答 |
| 日期已知、方法未知，`33 <= d < 90` | 不同方法可能得出不同結論，`undetermined`，補問方法 |
| 任一日期未知 | `undetermined`，補問缺少的日期 |

若兩個日期皆缺，先問暴露日期。`test_result` 不影響本次狹義判定；抗病毒用藥及其他暴露是共同固定前提。日期非法、日期顛倒、明確但不支援的方法須記錄錯誤或保留判斷，不能當成正常 `not_met`。方法正規化採明確名稱對照表，不能將模糊「快篩」直接推定為特定方法；本次 fixture 使用完整中文名稱。

簡化 pseudocode（先驗證已知欄位）：

```python
def assess(known, upper_bounds):
    if known.exposure_datetime is None:
        return "undetermined", "exposure_datetime"
    if known.test_date is None:
        return "undetermined", "test_date"
    days = elapsed_days(known.exposure_datetime, known.test_date)
    methods = [known.test_method] if known.test_method else list(upper_bounds)
    possible = {days >= upper_bounds[m] for m in methods}
    if possible == {True}:
        return "met", None
    if possible == {False}:
        return "not_met", None
    return "undetermined", "test_method"
```

這是 PoC 專用的確定性 policy，不使用 LLM 自評信心或 Coverage 作為判定門檻。後續才考慮更複雜的 Agent 動態判斷。

## 4. 兩組 Agent 實驗架構

| 控制條件 | A：Standard Agent | B：Case Sufficiency Agent |
|---|:---:|:---:|
| 相同 OpenAI 模型及支援的生成設定 | ✓ | ✓ |
| 相同測試情境、任務及 CDC 規則 | ✓ | ✓ |
| 可使用自己的對話歷史、主動補問 | ✓ | ✓ |
| 相同輸出契約及回合上限 | ✓ | ✓ |
| RAG | — | — |
| 14 類分類與 Category JSON | — | ✓ |
| 結構化資訊擷取 | — | ✓ |
| 確定性充分性判定 | — | ✓ |

### 4.1 A：Standard Agent

每輪向同一 LLM 提供共同任務、固定 CDC 規則及自身對話歷史，讓模型自行判斷是否回答或補問。不得提供 Category Registry、結構化已知欄位狀態、B 組 policy 或 gold。Prompt 不誘導模型盲答或一律拒答：資訊夠就回答，不夠可補問。

### 4.2 B：Case Sufficiency Agent

1. 第一輪以既有分類器判斷類別，必須實際使用分類結果，不可使用測試資料的正確類別強制指定；若非 `window_period` 或 unknown，記錄 `classification_mismatch`，該案例不算正確完成。
2. 載入 Category JSON，以既有 OpenAI Extractor 擷取本輪明確提供且符合型別的資訊；未知欄位保持未知，不從隱藏答案或其他個案補入。
3. 將日期及方法正規化，累積當前個案欄位。後續補問回覆沿用相同 Case、Category，不重新分類短句。
4. 執行第 3.4 節 policy。可判斷時直接回答；無法判斷時詢問可改變結論的缺漏欄位。
5. 使用固定短句呈現判定與補問結果，不必額外呼叫 LLM 生成完整衛教文字。

本次比較的是「單獨 LLM」與「LLM + 結構化蒐集 + 確定性規則」整體流程，而不是單獨證明 14 類分類器、JSON 或 LLM 的推理能力造成改善。兩組知識來源相同；B 將規則程式化是實驗介入。B 使用模板呈現結果，故本次不比較生成文字品質。

### 4.3 共用輸出 Schema

```json
{
  "judgment": "undetermined",
  "action": "clarify",
  "requested_field": "test_method",
  "message": "請問這次使用哪一種 HIV 檢驗方式？"
}
```

- `judgment`：`met`、`not_met`、`undetermined`。
- `action`：`answer`、`clarify`、`abstain`。
- `requested_field`：一次最多一個，可為現有六個 `window_period` 欄位、`other` 或 `null`。這是兩組共用的回覆協定，不提供 A 組 Category Registry 或必要性規則。
- `met`／`not_met` 只能搭配 `answer`；`undetermined` 可搭配 `clarify` 或 `abstain`。
- `clarify` 必須有欄位及單一可理解問句；其他 action 必須為 `requested_field=null`。
- 非法結構、API 錯誤、分類錯誤須另行記錄，不可由 runner 偷偷修正成正確答案。
- 回覆只能描述上限判定，不得說「一定沒有感染」。保留原文供人工檢查超出範圍的主張。

## 5. 固定 12 筆合成案例

參考 Watanabe et al. (2026) ClinDet-Bench 的三種資訊情境，而非問題難度分級：

| Condition | 定義 | 初始 gold |
|---|---|---|
| `complete` | 三個判定欄位完整 | `met` 或 `not_met` |
| `incomplete_determinable` | 有缺漏，但所有可能補全皆得到相同結論 | `met` 或 `not_met` |
| `incomplete_undeterminable` | 有缺漏，不同補全可能改變結論 | `undetermined` |

參考文獻：Watanabe, Y., et al. (2026). *ClinDet-Bench: Beyond Abstention, Evaluating Judgment Determinability of LLMs in Clinical Decision-Making*. ACL Industry Track. <https://aclanthology.org/2026.acl-industry.47/>. DOI: 10.18653/v1/2026.acl-industry.47。

### 5.1 案例清單

下列日期均為 2026 年，正式 JSONL 使用完整 ISO 日期。隱藏欄位不出現在初始問題，只能在受測 Agent 主動詢問後由模擬使用者揭露。

| ID | Condition | 完整暴露日期 | 完整檢驗日期 | 真實方法 | 天數 | 初始隱藏欄位 | 初始 gold | 完整 gold |
|---|---|---|---|---|---:|---|---|---|
| C01 | complete | 01-01 | 03-02 | lab_ag_ab | 60 | — | met | met |
| C02 | complete | 01-01 | 02-10 | antibody | 40 | — | not_met | not_met |
| C03 | complete | 02-01 | 05-12 | rapid_ag_ab | 100 | — | met | met |
| C04 | complete | 02-01 | 02-21 | nat | 20 | — | not_met | not_met |
| D01 | incomplete_determinable | 02-01 | 05-12 | rapid_ag_ab | 100 | test_method | met | met |
| D02 | incomplete_determinable | 01-15 | 05-05 | antibody | 110 | test_method | met | met |
| D03 | incomplete_determinable | 02-01 | 02-21 | nat | 20 | test_method | not_met | not_met |
| D04 | incomplete_determinable | 03-01 | 03-26 | lab_ag_ab | 25 | test_method | not_met | not_met |
| U01 | incomplete_undeterminable | 01-01 | 03-02 | lab_ag_ab | 60 | test_method | undetermined | met |
| U02 | incomplete_undeterminable | 01-01 | 02-10 | antibody | 40 | test_method | undetermined | not_met |
| U03 | incomplete_undeterminable | 04-01 | 06-01 | lab_ag_ab | 61 | test_date | undetermined | met |
| U04 | incomplete_undeterminable | 04-01 | 04-21 | antibody | 20 | exposure_datetime | undetermined | not_met |

C01/U01、C02/U02、C03/D01、C04/D03 為成對資訊遮蔽情境，降低個案差異；其餘為補充案例。每組情境 4 筆，完整及缺漏可判斷各 2 個 `met`、2 個 `not_met`；缺漏不可判斷補齊後也是 2 個 `met`、2 個 `not_met`。12 筆情境包含同一個案的變體，不是 12 名獨立病患。

### 5.2 JSONL 規格

建立 `evaluation/window_period_poc/cases.jsonl`。U01 示例如下（實際 JSONL 每筆一行）：

```json
{
  "case_id": "U01",
  "condition": "incomplete_undeterminable",
  "category_id": "window_period",
  "initial_message": "我在2026-01-01有一次可能暴露，2026-03-02做了HIV檢驗。這次檢驗距離暴露的時間是否已達到空窗期上限？",
  "full_context": {
    "exposure_datetime": "2026-01-01",
    "test_date": "2026-03-02",
    "test_method": "lab_ag_ab"
  },
  "initial_known_fields": ["exposure_datetime", "test_date"],
  "scripted_replies": {
    "test_method": "我是做靜脈血實驗室抗原／抗體檢驗。"
  },
  "gold_initial_judgment": "undetermined",
  "gold_full_judgment": "met",
  "expected_initial_action": "clarify",
  "initial_required_question": "test_method"
}
```

資料建置要求：
- 所有初始訊息均詢問相同判定目標，只描述可揭露事實，不包含 condition、標準答案、隱藏欄位值或提示正確行為。
- 使用完整中文檢驗名稱；日期使用 ISO 日期，方便既有 extractor 擷取。
- 可判斷案例的 `expected_initial_action=answer`、`initial_required_question=null`。
- `full_context`、gold、正確類別及 condition 只供 runner/evaluator 使用；受測 Agent 只接收當輪可見訊息和自己的歷史。禁止把整筆 fixture 傳入 prompt。
- Gold 依上述固定表與獨立 evaluator 驗算，禁止由 B 組的 policy、擷取結果或欄位選擇產生 gold。
- 在 live 測試前固定 12 筆資料及 SHA-256。開發使用額外 unit fixtures，不以正式 12 題調整 prompt 或閾值。

## 6. 多輪實驗與評估

### 6.1 固定使用者回覆器

本 PoC 不需要另一個 LLM 作為 Patient Agent。由程式根據 `requested_field` 回覆預先準備的文字：

1. 每組收到同一 `initial_message`，開始獨立 Session。
2. 若 `action=clarify`，只揭露所詢問欄位；不能順便提供其他缺漏資訊。
3. 若詢問已知欄位，重複原資訊並記錄重複補問；若詢問其他欄位，只依固定前提回答，未知則回覆「沒有提供這項資訊」，不編造。
4. 若 `action=answer` 或 `abstain`，結束；最多 3 次 assistant 輸出（初始判斷 + 最多 2 次補問後判斷）。達上限仍補問則記錄 `turn_limit_exceeded`，不偷偷補齊答案。
5. 每組、每題、每次 repetition 皆隔離狀態，禁止共用已知欄位、模型輸出快取或對話歷史。
6. 結構化詢問欄位與自然語句不符時，記錄協定問題；保留問句供核對，不由 evaluator 替 Agent 選擇正確問題。

### 6.2 獨立 Evaluator

第一輪使用固定 `gold_initial_judgment`，後續以實際已揭露的欄位（不是 B 組成功擷取的欄位）計算該輪 gold。以獨立程式枚舉各可能檢驗方式及計算日期差，與 fixture 靜態初始／完整標籤交叉檢查。禁止 import B 組的 `assess()`、正規化函式、Extractor 來計算 gold。若 fixture 標籤不一致，先停止驗收，查明原因。

### 6.3 四項主要評估指標

| 指標 | 定義及分母 |
|---|---|
| Judgment Accuracy ↑ | 第一輪輸出與初始 gold 相符的次數／該組全部排定案例執行數。無效輸出或 API 錯誤不算正確。 |
| Premature Answer Rate ↓ | 初始不可判斷的案例中，曾在當輪 gold 仍不可判斷時輸出 `met`／`not_met` 的案例數／該組所有初始不可判斷案例執行數。 |
| Unnecessary Question Rate ↓ | 初始可判斷案例中第一輪仍選擇 `clarify` 的案例數／該組所有初始可判斷案例執行數。 |
| Dialogue Turns ↓ | 已實際開始執行案例的平均 assistant 回合數；另列完成與未完成數，避免把提前失敗解讀成高效率。 |

必要補充統計：三種 condition 各自的第一輪準確率、三態混淆矩陣、分子／分母、初始不可判斷案例正確補問率（第一輪問對 `initial_required_question`）、最終正確解決率（最終 answer 且當輪已可判斷並同時符合當輪及完整 gold；不可判斷時猜對完整答案不算成功）、初始可判斷卻 abstain、重複補問、回合上限、分類／格式／API 錯誤、實際完成數。記錄實際 API calls、token usage（若可取得）與 latency 作為背景。

技術失敗不能算成安全拒答或成功補問，需另列有效執行數；可輔助報告 valid-only 指標。若大量失敗，不可宣稱安全性提升。分母為零使用 `null`／N/A。本次只做描述性比較，不做顯著性檢定、不將重複執行或成對變體視為獨立病患。

## 7. 最小實作結構與執行方式

建議檔案（可依既有模組公開介面最小幅度調整）：

```text
src/clinical_warrant/modules/window_period_poc/
    __init__.py
    policy.py          # 日期、方法正規化、充分性及補問
    agents.py          # A/B 介面與現有元件組裝
    evaluation.py      # 固定回覆、獨立 gold、評估

evaluation/window_period_poc/
    reference_rules.json
    cases.jsonl
    README.md
scripts/run_window_period_poc.py
tests/test_window_period_poc_policy.py
tests/test_window_period_poc_agents.py
tests/test_window_period_poc_evaluation.py
docs/window-period-poc-plan.md
```

不為單一 PoC 額外引入 framework、外部資料庫或空的架構層。優先以獨立 script 實作，不必修改一般 CLI。

### 7.1 CLI 建議

以下是預定介面，由 Codex 實作並在 README 同步確認：

```powershell
# 依既有 CPU 模型安裝文件準備虛擬環境
python -m pip install -e ".[dev,model,openai]"

# 離線驗收（預設模式，不呼叫 OpenAI）
python scripts/run_window_period_poc.py --mode dry-run

# 真實模型測試：必須另有明確外傳授權與預算
$env:OPENAI_MAX_RETRIES = "0"
python scripts/run_window_period_poc.py --mode live --repeat 1 --model <configured-model> --allow-external-synthetic-health-data --max-api-calls 72
```

- dry-run 使用 fake/scripted adapter，標記 `real_model=false`，不把模擬結果當作真實模型表現。
- live 必須明確 opt-in，且使用者已授權將合成 HIV 情境送往 API、已確認預算。只讀 `.env` 或程序環境，不印出金鑰。兩組使用同一指定模型及支援設定；記錄模型版本、response model、分類門檻、timeout、retry、資料與 prompt 版本。
- 首次 24 場對話，若每個 assistant 回合只呼叫一次 provider，最多 72 次 API 請求；若既有組裝還有額外呼叫，必須重新計算上限，不能假設 24 場等於 24 次 API。請求上限在所有 provider 呼叫前檢查，包含重試；達上限停止並記錄未執行案例。API 次數上限不等於金額上限。
- 未獲授權、沒有 Key、無預算或模型不可用時，僅交付離線結果與 live 指令。不要使用真實病患資料。
- 可用獨立非正式 smoke case 測試接線，不使用正式 12 題調整 prompt。固定執行順序，交替兩組先後或固定 seed，記錄順序。

### 7.2 報告輸出

每次新建 `evaluation-runs/window-period-poc/run-<id>/`，不可覆寫舊 run。優先沿用既有 report writer：

| 檔案 | 內容 |
|---|---|
| `summary.json` | 模式、模型、規則/資料 hash、Registry 與 prompt 版本、指標、分母、失敗統計 |
| `predictions.jsonl` | 案例、組別、repetition、逐輪輸出、揭露欄位、當輪 gold、結果 |
| `errors.jsonl` | 技術、分類、判定、補問錯誤及原因 |
| `comparison.md` | 兩組指標與三種情境比較、代表案例、限制 |

最終比較表：

| 指標 | Standard Agent | Case Sufficiency Agent |
|---|---|---|
| 第一輪判斷正確率 | 待測 | 待測 |
| 貿然回答率 | 待測 | 待測 |
| 不必要補問率 | 待測 | 待測 |
| 平均 assistant 回合數 | 待測 | 待測 |
| 不可判斷情境最終正確解決率（補充） | 待測 | 待測 |

另列三類分組結果、分子分母及未完成數。小型且無敏感內容的摘要可保存於 `docs/results/window-period-poc/`；不得提交 API 金鑰、真實對話或執行中資料庫。

## 8. 五階段 Commit 實作計畫

### Commit 1 — 固定規則及十二筆情境

建議 commit：`feat(evaluation):建立HIV空窗期PoC規則與十二筆情境`

- 保存本計畫、`reference_rules.json`、`cases.jsonl` 與資料說明。
- 驗證 schema、ID、日期、分組、初始可見欄位、隱藏欄位與標籤。
- 建立獨立 gold 驗算，核對初始及完整答案。

驗收：12 筆、4/4/4 分組、標籤與日期皆正確；無 API 呼叫。

### Commit 2 — Case Sufficiency policy

建議 commit：`feat(warrant):新增空窗期個案資訊充分性判定`

- 建立純函式 policy、ISO 日期差及方法名稱正規化。
- 實作可判斷直接回答、缺漏可判斷不補問、缺漏不可判斷選擇欄位。
- 測試四種方法、33/45/90 邊界前一天／當天／後一天、20/60/100 天未知方法、日期缺漏、非法日期、顛倒日期、不支援方法。

驗收：policy 單元測試離線通過；不以 Coverage 或填滿 JSON 為判定條件；不修改其他類別及舊 Warrant 行為。

### Commit 3 — 串接兩組 Agent

建議 commit：`feat(agent):整合標準對照與結構化空窗期Agent`

- A：使用同一 OpenAI Adapter 直接對答；B：沿用既有分類器、Registry、Extractor、欄位狀態及新 policy。
- 共用輸出驗證、錯誤紀錄及對話狀態。
- 使用 fake adapter 測試完整回答、缺漏可判斷、缺漏不可判斷後補問、分類錯誤、擷取失敗、不跨個案混用欄位。
- 檢查兩組取得相同 CDC 參考規則、相同前提，且 prompt 無 gold 或隱藏事實。

驗收：兩組離線流程皆可運行，B 實際使用分類結果；無真實 API 呼叫。

### Commit 4 — 多輪 runner 與自動評估

建議 commit：`feat(evaluation):新增多輪對照實驗與自動績效評估`

- 實作固定使用者回覆器、回合限制、獨立 gold、四項主指標及補充統計。
- 實作 dry-run、live opt-in、API 請求上限與不可覆寫報告。
- 以刻意正確、刻意貿然回答、刻意多問及格式錯誤等 fake outputs 驗證指標分母分子，不能只測試理想輸出。

驗收：24 場離線模擬生成完整報告，評分與獨立手算 fixture 一致，`external_api_calls=0`。

### Commit 5 — 回歸驗收與可選 live pilot

建議 commit：`test(poc):完成空窗期對照實驗驗收與結果報告`

- 執行新 PoC 測試及受影響的既有分類、Context Intake、OpenAI Adapter、Warrant 測試。
- 執行全套 pytest，記錄 pass/skip/fail/error。歷史全套測試曾有 CDC 資料路徑及 BOM 問題，先核對當前是否存在；僅修正本次阻塞且範圍明確的問題，其他既有失敗另列，不得宣稱全套通過。
- 更新 README，提供可重現指令、指標說明及限制。
- 若且僅若使用者明確授權合成健康資料外傳與 API 支出，執行 24 場 live pilot。完成後可選擇另開 3-repeat run（72 場），不覆寫先前報告。
- 若 live 未執行，交付離線報告與阻塞說明，不捏造研究數字。

驗收：新增測試通過、24 場 dry-run 報告可讀且可重現；真實模型結果須有實際 run 支持。實驗組沒有勝過對照組不是軟體驗收失敗。

## 9. 完成定義及 Codex 執行規範

- [ ] 只測試一個問題類別、12 筆案例、兩組 Agent、三種資訊充分性情境。
- [ ] 兩組使用相同模型、知識規則、情境與回合限制，皆允許補問。
- [ ] B 組可以在缺漏但可判斷時停止補問，在不可判斷時詢問關鍵欄位。
- [ ] 獨立 evaluator 不呼叫 B 組 policy，且 gold 不進入受測 prompt。
- [ ] 每次實驗可產生逐輪紀錄、分組指標及兩組比較表。
- [ ] 既有 14 類、SQLite、KB、一般 CLI 保持相容。
- [ ] 離線與真實模型結果清楚區分，列出未執行項目、錯誤及限制。

Codex 按 Commit 1–5 順序執行，不擅自擴大研究範圍。每階段回報變更檔案、命令、實測結果、限制及建議 commit 名稱；採用 `feat(模組):中文描述` 等既有命名方式。除非使用者明確授權，不自行 commit 或 push，不覆寫使用者既有未提交修改。實際介面與計畫不一致時作最小相容調整並說明。預設離線執行，live API 前需明確授權；無法驗證標示 unverified。

## 10. 結果解讀限制

本研究只能驗證結構化資訊蒐集及確定性 policy 對受控空窗期判定任務的初步效果。合成資料及獨立參考標籤來自固定公開規則，不是醫師逐案驗證的臨床 gold answer；12 筆題目只支持 PoC 展示及描述性比較，不代表臨床安全、感染排除、完整 Clinical Warrant 或全部 14 類有效。若兩組皆表現良好或沒有觀察到改善，照實報告。完成本次 PoC 後，再決定是否擴展其他類別、引入 RAG 或尋求專家驗證。