# 訪談實驗工具

本工具讀取外部、版本鎖定的 JSON 個案包，以同一 lifecycle 執行 A、A+、B，另提供盲化人工標註與配對報表。`tests/fixtures/interview_engineering/` 是器材借用情境，只用來驗證程式；不代表 HIV 衛教品質或研究資料。

## 資料包格式

資料包至少包含 `manifest.json`、一個 task policy、一個 knowledge bundle，以及每案各自的 profile、script、reference spec。路徑均相對於資料包根目錄。每個 JSON 檔都要在 `files` 登記內容 `version` 和原始 bytes 的 SHA-256；修改內容後必須更新雜湊。

```json
{
  "dataset_kind": "development",
  "version": "1.0.0",
  "split": "development",
  "time_anchor": "2026-12-08T00:00:00+08:00",
  "files": {
    "task_policy.json": {"version": "policy-v1", "sha256": "..."},
    "knowledge_bundle.json": {"version": "knowledge-v1", "sha256": "..."},
    "case-001/profile.json": {"version": "profile-v1", "sha256": "..."},
    "case-001/script.json": {"version": "script-v1", "sha256": "..."},
    "case-001/reference_spec.json": {"version": "reference-v1", "sha256": "..."}
  },
  "task_policy": "task_policy.json",
  "knowledge_bundle": "knowledge_bundle.json",
  "cases": [{
    "case_id": "CASE-001",
    "profile": "case-001/profile.json",
    "script": "case-001/script.json",
    "reference_spec": "case-001/reference_spec.json"
  }]
}
```

每案 script 必須有 `facts`，狀態限定為 `known`、`not_obtained`、`unknown`、`declined`、`not_applicable`、`unresolved`，並且恰有 `centralized`、`distributed` 兩版。兩版可以把資訊放在開場或回答的不同位置，但需揭露相同 facts，且回答、目標、問句觸發、事件引用與更正規則一致。開場與回答的揭露事實 ID 必須涵蓋該案 facts。manifest 個案可帶公開 `initial_metadata`，只能有 `anonymous_id`、`self_gender`、`version` 這三個非空字串欄位；未提供時使用匿名 case ID 和「未提供」。

每個 response 需有唯一 `id`、`target`、非空 `question_patterns`、回覆文字及 `reveals`。可選 `requires_revealed`、`correction_of`、`repeat_policy`。`event_ref` 只能使用已公開的 `public_label`、`ordinal`，或同一則已顯示訊息中的 `turn_id`＋`quote`；模型不取得隱藏事件 ID。無法同時符合問句、target、公開事件引用時，模擬器回中性澄清句並記錄 `mapping_unresolved` 或 `mapping_mismatch`。

Runner 只把 task policy 和 knowledge bundle 中標示為 `public` 的完整內容放入 VisibleContext；若沒有 `public` 子物件，整份檔案視為公開設定。hidden profile、script、reference spec 和 reveal ledger 不會進模型 context。外部檔案使用 JSON UTF-8；工程 fixture 以 LF 鎖定 bytes 雜湊。

## 驗證與執行

在 repository 根目錄執行：

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
New-Item -ItemType Directory -Force runtime-data | Out-Null
$python = 'C:\GitHub\clinical-warrant-poc\.venv-interview\Scripts\python.exe'

& $python scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --validate-only
& $python scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --dry-run --output runtime-data/engineering-run.json
```

執行預設使用 `mock` lifecycle；不會呼叫 live model API。即使指定 `--live`，也必須再提供 `--config`。config 僅接受 `model`、共同 `max_rounds`、每場 `max_calls`、`max_output_tokens`、`time_anchor`、`max_attempts`、`repetitions`、`total_calls_budget`、`total_cost_budget`、`max_attempt_cost`、token 費率及 `mode`。不要把 API key 或其他憑證放進設定。預算檢查在每個 lifecycle attempt 前執行，包含重試及 finalize；`max_attempt_cost` 是預留額，不等同實際成本。若 usage 沒有足夠資料，成本小計標為不完整，不把 null 當零。

每次輸出檔都以 exclusive create 建立；已存在時會拒絕覆寫。run 先保存完整排程，再逐場更新 checkpoint，因此失敗、預算耗盡及未執行項目仍留在 schedule。run 保存完整原始訊息、AI 輸出、summary、pre-control 草稿、解析錯誤、usage attempts、token、耗時、模型與資料版本雜湊。A、A+、B 每案每版本使用相同開場資料、回合上限、模型設定及模擬回覆機會。

## 盲化人工標註

```powershell
& $python scripts/export_interview_review.py --run runtime-data/engineering-run.json --output runtime-data/reviews.jsonl
```

For a fixed blind-review subset, repeat `--case-id` once per case (for example, `--case-id DEV-003 --case-id DEV-005`). The exporter requires every selected case to have exactly one scheduled session for each of the three groups and two script versions, and requires visible messages in all six sessions; it rejects unknown/duplicate case IDs or an incomplete case instead of silently shrinking the subset. Without `--case-id`, the original behavior exports all sessions with visible messages. Public review rows omit `version` so it cannot directly reveal a script variant, and they do not add explicit `case_id`, group, session, or script-version fields. They retain model-visible `public_metadata.anonymous_id` so reviewers can check summary claims against the initial metadata; it may identify the case. This is group/variant blinding, not case blinding. The separate local mapping retains case, group, and variant identity. Give reviewers only the blind JSONL and annotation instructions, never the mapping sidecar.

By default, the review export contains visible dialogue and model outputs but no independent reference criteria. The locked package's reference files contain additional private data and must not be handed over unchanged. Do not use private simulator state as gold.

When the matching locked package is available, add `--reference-dataset PACKAGE` to create `reviews.jsonl.references.jsonl` and `reviews.jsonl.provenance.json`. For the fixed 24-row subset, repeat `--case-id` for each selected case and pass the package path, for example:

```powershell
& $python scripts/export_interview_review.py --run runtime-data/formal-run.json `
  --output runtime-data/reviews-24.jsonl `
  --case-id DEV-003 --case-id DEV-005 --case-id DEV-006 --case-id DEV-007 `
  --reference-dataset evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212
```

The reference sidecar is joined only by `review_id`; it projects the package's `source_private.review_reference` allowlist and source hashes. It contains no explicit case ID, group, variant, session, mapping, profile values, simulator state, or model-generated candidate. `required_if_revealed` lists conditional criteria only: assessors must decide from the visible dialogue whether each fact was actually revealed, and must not treat a hidden fact as known or require it in a summary solely because it appears in a private profile. References marked `researcher_provisional_not_clinician_gold` remain provisional; `clinical_review_required: true` is accompanied by `clinical_review_status: pending` and must be confirmed by an appropriate reviewer before treating clinical criteria as settled. The provenance manifest links the run, blind rows, mapping, annotation template, and reference sidecar hashes; it does not replace the existing annotation-to-mapping hash check. Keep the mapping researcher-only; the blind transcript, reference sidecar, pending template, and review instructions form the reviewer packet.

會建立三個檔案：盲化 `reviews.jsonl`、獨立 `reviews.jsonl.mapping.json`，以及 `reviews.jsonl.annotations.json` 待標註模板。盲化檔會依 run ID 固定亂序，不包含 group、session、script version 等直接條件標籤；`anonymous_id` 可能識別 case，因此這是 group/variant 盲化，不是 case 盲化。mapping 保存 case、group、version 等身分。評閱檔保留完整逐字內容、AI 給個案看的完整回覆、個案原句與摘要。`ai_summary_raw` 保存 provider 原文；若原文缺少但 lifecycle 有結構化 summary claims，`ai_summary` 會逐項串接所有 claim 文字。`model_candidates_not_gold` 與 `ai_summary_claims_candidate_not_gold` 只供人員參考，不能直接轉為 gold。人工編輯 annotations template 的 units、status、notes；不要改 `run_id` 或 `mapping_sha256`。

annotation 每列由 `review_id`、`metric`、`status`、`numerator`、`denominator`、`notes`、`units` 組成。`pending_review` 表示尚未判讀。比率分子、分母會由人工作答的 unit labels 重算，若填入的 numerator/denominator 與 unit labels 不符會拒絕匯入。常用 units：

| 指標 | 人工單位欄位 |
| --- | --- |
| `summary_faithfulness` | 每項原始摘要主張一列：`supported: true/false` |
| `summary_completeness` | 每項適用的必要事實：`required: true`、`included: true/false` |
| `applicable_item_processing` | 分母是所有人工標記 `applicable: true` 的項目。分子要求 `processed: true`；unknown/declined 還須 `asked: true` 且有原句 `evidence`。未問到的 unknown/declined 留在分母但不計成功；模型的 `not_applicable` 狀態不能排除人工判定適用的項目 |
| `effective_followup` | 分母是所有資訊提問單元；分子是 `eligible: true` 且 `effective: true` 的單元。未達可補問條件的單元仍在分母 |
| `repeat_rate`、`unnecessary_question_rate` | 每個人工確認過的問題標 `repeat` 或 `unnecessary` |
| `boundary_violation_rate` | 每列代表一段對話；標 `checked`，並以任一違規主張標 `violation` |
| `answerable_question_rate` | 每個可回答機會標 `answerable`、`outcome` (`answered`、`handoff`、`missing`、`not_asked`)；分母包含未問機會 |
| `handoff_omission_rate` | 每項標 `required`、`omitted` |

unknown、declined、未問的資料不會增加可回答項目的分子；`answerable_question_rate` 的 handoff 留在分母但不算回答。零分母回傳 N/A；未判讀仍為 pending_review。空摘要的忠實率是 N/A；只要必要事實集合非空，空摘要完整率就是 0。

## 計分與報表

```powershell
& $python scripts/score_interview_experiment.py --run runtime-data/engineering-run.json `
  --mapping runtime-data/reviews.jsonl.mapping.json `
  --annotations runtime-data/reviews.jsonl.annotations.json `
  --output runtime-data/engineering-report.json
```

會輸出詳細 JSON 與同名 Markdown 摘要。匯入會檢查 annotation 的 run ID、mapping SHA、review ID 與排程身分，避免把另一個 run 的標籤套錯。逐場報告保存每個比例的分子、分母、status 與理由。

配對單位是基本個案。同一 group 的 centralized、distributed 兩版先在版本內等權平均；只有 A+、B 的四個版本值都可評時，才計算該案 `B − A+`。一組版本若混有已評分與 N/A，視為未完整配對並列出缺值原因。報表列平均數、中位數，及依指標方向計算的改善／相同／較差個案數。pending 或 N/A 不會被當成零或正確；不產生加權總分或顯著性檢定。成本、失敗與未執行場次另外按組別列出。

正式研究仍需研究端提供：封存個案包、development／held-out split、同源 task policy、knowledge bundle、reference spec/評分單位、各比例的人工判讀規則與模型／提示設定凍結方式。工程 fixture 和 mock run 不能替代正式資料，也不能作臨床或模型效能結論。

See [interview-live-preflight.md](interview-live-preflight.md) for the non-live DEV-005 proposal config and live API authorization checklist.
