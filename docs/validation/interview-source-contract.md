# 訪談來源與事實傳輸契約

本文件說明既有結構化輸出與本機驗證規則，不變更 `interview.v1` 對外資料契約。A／A+ 使用 `interview-prompts.v4`，B 使用 `interview-prompts.v7`；三組摘要沿用相同欄位形狀，但 B 的來源驗證較嚴格。

## 摘要輸出格式

Finalize 的 `summary_claims` 必須恰有七個鍵：`basic_data`、`main_needs`、`known_facts`、`education`、`information_status`、`handoff`、`end_reason`。每個值都是零或一筆 claim 的陣列；claim 只含 `claim_id`、`text`、`source_refs`，不含 section。空陣列表示沒有足夠證據的內容。

B 的前六個摘要區塊若有 claim，必須提供可見來源；`end_reason` 例外。結構化 schema 只限制輸出形狀，不保證模型或 API 一定成功。

## 時間精度與傳輸

`time_precision` 可為 `year`、`month`、`day`、`relative`、`unknown` 或 `datetime`。KNOWN 時間事實若有值，必須同時有精度；`time_text` 為 null 時，`time_precision` 也必須為 null。

B 的時間事實若有 `time_text`，傳輸中的 `value` 必須為 null，並選擇可見來源中的 `TIME_*` 識別碼，或可見對話來源的 `{source_id: SRC_*, start, end}` 範圍。本機先還原並驗證來源，再確認時間文字是所引對話內容的原文片段；只有通過驗證後，才從原文字面建立 KNOWN 值。不能補年份、轉成 ISO 日期或翻譯文字。傳輸中的 `value` 若不是 null，會被拒絕，不會自動覆寫。

原始模型輸出不可直接傳 `time_text` 字串；只有解碼到內部 DTO 後才是有效資料。沒有舊格式相容 fallback。若 `time_text` 為 null，KNOWN 非時間事實須有非 null JSON scalar，其他狀態的值必須為 null。

公開 `task_policy.temporal_fields` 若存在，必須是唯一且非空字串的欄位清單；清單中的 KNOWN 時間欄位不能以 scalar `value` 繞過字面時間驗證。欄位名稱本身不會被用來猜測時間性質；未宣告欄位仍按來源和狀態規則驗證。新增時間欄位須另建有版本的 policy。

例：可見來源為 `11/10` 時，選取該時間識別碼或精確對話範圍，傳 `value=null` 並提供原有精度。驗證後保存的 KNOWN 值是 `11/10`，不加年份、不轉格式。

## 六種事實狀態

| 狀態 | 意義 | 傳輸值 |
| --- | --- | --- |
| `known` | 明確確認，包含明確否定 | 非 null scalar；時間事實可用通過驗證的 literal-time transport |
| `not_obtained` | 尚未取得 | null |
| `unknown` | 明確不知道 | null |
| `declined` | 拒答 | null |
| `not_applicable` | 已述適用條件排除該項 | null |
| `unresolved` | 尚待釐清 | null |

例如，沒有藥袋或照片是 `known + false`；不知道藥名是 `unknown + null`。兩者都不能推出藥名或交互作用。`false` 和 `0` 都是有效的已知值。非 KNOWN 狀態若帶值會被拒絕，不會改寫成其他狀態。除 `not_obtained` 外，狀態需要可見證據；事實狀態器也會在套用更新批次前檢查狀態、值與證據。

## B 的來源參照

B 的對話來源參照使用實際可見訊息的 `turn_id`，並以該訊息的完整原文作 `quote`。Metadata 參照必須精確對應允許公開欄位的非空字串值。知識來源參照須使用可見來源的 ID、版本與原文片段。

來源識別碼與原文比對可供重現，但不證明模型主張正確或符合臨床情境；仍需人工審查。輸出 schema 與本機驗證均保留對可見來源身分及 quote 的檢查。
