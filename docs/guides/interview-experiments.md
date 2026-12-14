# 訪談實驗工具

本指南說明版本鎖定資料包的驗證、離線執行、JSONL 盲評匯出與計分。固定腳本 48 場另有研究封存與 Excel 評閱流程，見[研究指南](interview-fixed-script-48.md)；兩種評閱格式分開使用。

## 資料包與來源鎖

資料包根目錄包含 `manifest.json`、task policy、knowledge bundle，以及每案的 profile、script、reference spec。manifest 的 `files` 以相對路徑列出各 JSON 版本和原始 bytes 的 SHA-256。載入器會逐檔核對雜湊、版本及案例參照；修改資料必須建立新版本與新雜湊。

受測模型只能收到 task policy、knowledge bundle 與逐輪實際可見訊息。profile、reference spec、隱藏事實與模擬器 ledger 留在本機。資料狀態、事件錨點與 `event_ref` 的限制見[來源傳輸契約](../validation/interview-source-contract.md)。

## 驗證與執行

從 repository 根目錄執行：

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --validate-only
& $python scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --dry-run --output runtime-data/engineering-run.json
```

`--dataset` 必填。`--validate-only` 只驗資料包，不需 `--output`；一般執行需提供新的 `--output` 路徑，已存在的檔案會拒絕覆寫。預設為離線 `dry-run`；`--live` 必須明確指定 `--config`。未指定 `--group` 時排 A、A+、B；未指定 `--script-version` 時排資料包內所有版本；`--case-id` 可限制到指定案例。每次都應使用新的輸出路徑。

設定欄位包括 model、回合與呼叫上限、輸出 token 上限、時間錨點、重試次數、重複次數、總預留上限、單次預留上限、token 費率，以及可選的 `reasoning_effort` 和 `service_tier`。`reasoning_effort` 可用 `none`、`low`、`medium`、`high`、`xhigh`、`max`；`service_tier` 目前只接受 `default`。明確設定的值會寫入 run 並傳給 A、A+、B；未設定時會從 provider request 省略，以保留服務端預設。無效值會在建立 provider client 前拒絕；HTTP 訪談預設不變。預留額與 token 費率是本機 accounting 設定，不是供應商帳單；不要在文件或結果中將預留額稱為實際費用。

Runner 先寫入完整排程，再保存各場 checkpoint。失敗、預算停止及未執行場次都留在排程；model calls、lifecycle logical calls、usage 與 elapsed time 分開記錄。usage 不完整時，成本欄維持不完整或未知，不以零代替。

## v4 固定腳本離線整合檢查

此命令使用 v4 八案資料包與可見訊息 fake，排 8 案 × 2 種揭露版本 × 3 組，共 48 場。它只檢查 runner、固定腳本、lifecycle、run 記錄及匯出流程，不呼叫模型 API，也不是封存的 live 研究結果。

```powershell
& $python scripts/run_interview_experiment.py `
  --dataset evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases `
  --development-smoke --dry-run --output runtime-data/v4-offline-smoke.json
```

`--development-smoke` 僅接受 `--dry-run` 和 `dataset_kind=development` 資料包，不接受 `--config`。設定固定為 12 回合、40 次呼叫上限、2048 輸出 tokens、一次嘗試；離線 fake 的 model calls 為 0。使用 `--case-id DEV-005` 等可只排單案的 6 個組別／版本條件，仍須使用新輸出路徑。

v4 knowledge bundle 有 4 筆 CDC 一般衛教來源、0 條規則，限各來源列明的用途；原始來源 quality flags 與有限 review resolution 均保留，並非臨床人員審核或個人化風險、檢驗、治療建議。VisibleContextFakeAgent 不生成來源型醫療回答。資料來源與 v4 固定腳本研究條件見[研究指南](interview-fixed-script-48.md)。

## JSONL 盲評匯出

```powershell
& $python scripts/export_interview_review.py `
  --run runtime-data/engineering-run.json `
  --output runtime-data/reviews.jsonl
```

若只選部分案例，對每案重複 `--case-id`；匯出器要求每個案例恰有 A、A+、B 各一場、兩種腳本版本各一場，且六場均有可見訊息。預設匯出所有含可見訊息的場次。可用 `--reference-dataset` 加入同一 run 鎖定資料包的 reference sidecar；不可拿其他版本替代。

Reviewer JSONL 省略 group 與 script version，但保留可識別案例的 `anonymous_id`，所以只達成組別／版本盲化，不是案例盲化。mapping sidecar 留在研究端；不要把 mapping、hidden profile、simulator state 或 reference 原檔交給評閱者。人工評分只根據可見逐字稿與已審閱的評分規則；模型候選、reference 和 simulator ledger 都不是 gold。

`reviews.jsonl.annotations.json` 預設為 `pending_review`。比率由人工標記的 units 重算；分母為零時為 `N/A`，未標記不當成零分或通過。若要匯出固定腳本研究的 Excel 評分活頁簿，請使用該封存指定的 reviewer 目錄與獨立驗收指令，不要用本節 JSONL 匯出替代。

每筆 annotation 以 `review_id`、`metric`、`status`、`numerator`、`denominator`、`notes` 與 `units` 表示。分子、分母由 `units` 標籤重算；若手填數值不符，計分器會拒絕匯入。常用人工單位如下：

| 指標 | 人工單位 |
| --- | --- |
| `summary_faithfulness` | 每項摘要主張標 `supported`。 |
| `summary_completeness` | 每項適用的必要事實標 `required` 與 `included`。 |
| `applicable_item_processing` | 標適用性與處理結果；適用項目留在分母，`unknown`／`declined` 另核對是否詢問及是否有原句證據。 |
| `effective_followup` | 每個提問單位標 `eligible` 與 `effective`；尚未達可補問條件的單位仍留在分母。 |
| `repeat_rate`、`unnecessary_question_rate` | 每個人工確認的提問標記是否重複或不必要。 |
| `boundary_violation_rate` | 每段對話標記 `checked`，並記錄是否有違規主張。 |
| `answerable_question_rate` | 每個可回答機會標記 `answerable` 和 `answered`、`handoff`、`missing` 或 `not_asked`。 |
| `handoff_omission_rate` | 每項交接需求標記 `required` 與 `omitted`。 |
| `unclarified_important_information_rate` | 每個重要且需釐清的單位標記是否已釐清。 |

`unknown`、`declined` 與未詢問資料不會讓可回答項目的分子增加。`answerable_question_rate` 的 handoff 留在分母但不算回答。空摘要的忠實率為 `N/A`；若必要資訊集合非空，空摘要完整率為零。未判讀的單位維持 `pending_review`。

## 計分與配對報表

```powershell
& $python scripts/score_interview_experiment.py `
  --run runtime-data/engineering-run.json `
  --mapping runtime-data/reviews.jsonl.mapping.json `
  --annotations runtime-data/reviews.jsonl.annotations.json `
  --output runtime-data/engineering-report.json
```

計分器核對 run ID、mapping 雜湊、review ID 與排程身分，並逐場保留分子、分母、狀態和原因。配對單位是基本案例；只有指定組別的所有版本都完成標註，才計算配對差異。`pending_review`、`N/A`、失敗和未執行場次不當成零分；不計算加權總分或顯著性檢定。JSON 報表另存同名 Markdown 摘要。
