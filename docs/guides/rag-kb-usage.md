# RAG Knowledge Base 使用與驗收

此文件說明本機離線 build、merge、validate 的最小操作及驗收結果。來源、文件與區塊資料契約見[資料契約 v1](../design/rag-kb-schema.md)。

## 建置 CDC 快照

目前 checkout 不含 CDC QA 快照或 manifest。先依[資料蒐集指南](data-collection.md)取得快照，再執行以下命令；命令不會自行蒐集網頁。`--as-of` 與 `--stale-after-days` 必填；`--usage-decision` 必須依目標用途與來源證據判定。若尚未確認，使用 `unknown`，文件會保留並依品質結果隔離。

```powershell
.\.venv\Scripts\clinical-warrant.exe kb build --adapter cdc_qa --source-root data/archive/datasets/tw_cdc_hiv_qa --input data/archive/datasets/tw_cdc_hiv_qa/qa.jsonl --output-dir evaluation-runs/kb-cdc --intended-use local_reference --usage-decision unknown --as-of 2026-11-22 --stale-after-days 1095
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-cdc
```

只有七個 run 檔會進入正式輸出：`documents.jsonl`、`chunks.jsonl`、`issues.jsonl`、`rejected.jsonl`、`reviews.jsonl`、`quality_report.json`、`manifest.json`。manifest 記錄輸入及輸出 SHA-256；`reviews.jsonl` 即使沒有人工審查也會存在且為空檔。

## 匯入 generic JSONL

`--rights-config` 必須是 UTF-8 JSON object，包含完整權利欄位。未知權利應維持 `unknown`；不得為了取得 chunks 假設授權。可選的 `--mapping` 將邏輯欄位映射到來源欄名。

```json
{
  "status": "unknown",
  "statement": "Reuse terms have not been verified.",
  "policy_locators": [],
  "intended_use": "local_fixture_validation",
  "usage_decision": "unknown"
}
```

```powershell
.\.venv\Scripts\clinical-warrant.exe kb build --adapter generic_jsonl --input tests/fixtures/kb_generic.jsonl --output-dir evaluation-runs/kb-generic --dataset-id example_articles --attribution "Example Publisher" --rights-config rights.json --as-of 2026-11-22 --stale-after-days 1095
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-generic
.\.venv\Scripts\clinical-warrant.exe kb merge --inputs evaluation-runs/kb-cdc evaluation-runs/kb-generic --output-dir evaluation-runs/kb-merged
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-merged
```

輸出目錄必須不存在；build/merge 不會覆寫既有 run。`--strict` 預設為 false；啟用後，任何 error issue 或 rejected row 都會使操作非零失敗。失敗診斷目錄含 `failure.json`、`issues.jsonl`、`rejected.jsonl`，不含成功 manifest；非 strict 可發布有效剩餘資料，但報告仍會列出拒收與隔離。

人工審查紀錄由受信任的審查流程提供，不是此 CLI 的審查介面。每行格式如下，`review_ref` 是同一 run 中的邏輯參照鍵：

```json
{"review_ref":"review:example","record":{"document_id":"example_articles:article-1","document_version":"sha256:<64 lowercase hex>","source_fingerprint":"<64 lowercase hex>","flags":[],"decision":"approved","reviewer":"Reviewer name","reviewed_at_utc":"2026-11-22T00:00:00Z","reason":"Reviewed for the recorded intended use."}}
```

Run 驗證會核對 review ref、文件版本、來源指紋、決策與 flags；改變內容、來源或用途後，舊審查不可沿用。`approved` 不能覆蓋 `usage_decision="prohibited"`。quality flags 只描述資料與來源完整性，不代表臨床正確性審核。

## Interview Knowledge Bundle 發布與版本鎖定

整合 crawler 會在候選目錄產生 `knowledge_bundle.candidate.json`、`review_queue.jsonl`、`coverage_report.json` 與 `provenance_manifest.json`。候選來源的 `status` 為 `candidate`、`scope_classification` 為 `pending_review`、`allowed_uses` 為空，不能用於 live interview。人工逐來源核對原文、日期、用途、重用權利、附件與限制後，填妥 review JSONL：`scope_review` 要選 `general_education`、`conditional_information` 或 `out_of_scope`，並填寫 `scope_basis`、完成 `scope_classification_verified`。只有明確核對為 `general_education` 且完成全部檢核的來源會進入已發布來源清單；其餘審查仍保存在 `review_records.jsonl` 稽核檔，不會成為 runtime 來源。重用權利必須有明確決策與 `rights_review.basis`，不能從 KB 的 `usage_decision=unknown` 自動推出允許。

```powershell
python -m clinical_warrant.modules.knowledge_base.bundle_exporter publish-reviewed `
  --candidate-dir evaluation-runs/interview-knowledge/snapshot-20261209-verified `
  --reviews-jsonl evaluation-runs/interview-knowledge/snapshot-20261209-verified/review_queue.reviewed.jsonl `
  --output-dir evaluation-runs/interview-knowledge/snapshot-20261209-verified/published `
  --reviewer "Reviewer name"
```

發布程式只輸出被核准的一般衛教來源，並以核准來源與 review records 計出新的非空 `version`；發布 manifest 同時記錄 candidate、published bundle 與 review records 的 hash。內容變更會使舊審查失效。逐來源完成全部 review checks、確認日期與用途、提供 `rights_review` 決策/依據及非空 `reason`、`scope_basis` 後，Bundle 發布可對 `rights_unknown`、`staleness_review`、`time_sensitive` 做此用途限定的明確人工解決；時間相關理由必須引用來源所載更新日期，並說明依據的 current guidance、current guideline、current policy 或 currency。核准來源會保留 `review_resolution`，其中記下被解決 flags、審查者、時間、理由、scope basis 與原始 KB quality。這不會改寫 KB run 原有 flags，也不會自動代表醫療內容已由臨床專家核實。

未知更新日期仍維持 null 並阻止核准；`attachment_dependency`、parser 或 snapshot 未驗證等其他 quality flags 仍阻止 Bundle 發布。專案目前沒有獨立的 KB quality review CLI；這些 flags 必須依來源證據修正原始輸入或 parser/快照驗證問題，然後以新路徑重跑 KB build 和 validate。不能手動改寫生成的 KB JSONL，也不能用 Bundle review 覆蓋未解決的 KB flags。明確 `prohibited` 的重用權利不能發布。`approved` 僅表示該來源已通過記錄在案的來源、範圍與用途審查；規則仍為空，除非另有具證據的規則審查。

要把已發布 Bundle 接到開發實驗，建立新的資料包目錄，不要改寫 `dev_hiv_interview_v1`。鎖定命令會複製原開發資料包、載入已發布 Bundle、更新 `manifest.json` 的版本與 SHA-256，再重新載入驗證；同一資料包的 A、A+、B 都從同一份 Bundle 提供衛教來源。

```powershell
python tools/lock_interview_knowledge_bundle.py `
  --source-dataset evaluation/interview/development/dev_hiv_interview_v1 `
  --bundle evaluation-runs/interview-knowledge/snapshot-20261209-verified/published/knowledge_bundle.json `
  --output-dir evaluation/interview/development/dev_hiv_interview_v2_cdc_20261209
```

目標資料包必須是新路徑；輸出 Manifest 會保存 Bundle `version`、檔案 SHA-256 與來源資料包 Manifest SHA-256，Runner 的 run record 也會記錄該 Manifest hash 及所有檔案 hash。已宣告 status 的 Bundle 只有 `approved` 可供 live run；candidate、awaiting、未知或 null status、未核准來源、空 `allowed_uses` 與不符合現有 `evaluate_rule` 契約的規則都會在建立 run 檔前被拒絕。舊資料包未宣告 Bundle status 仍可重現舊工程流程；dry-run 也保留舊資料包的離線驗證行為。

上述 SHA-256 只鎖定實驗輸入內容，不能證明醫療內容安全或具臨床效力。A/A+/B 共用同一已核准公開內容；B 額外執行結構化事實與規則檢核，不會獲得較多來源知識。

### 2026-12-09 實際蒐集結果

本次真實 CDC 蒐集存於 `data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/`，實際取得 119 筆 FAQ。通過快照來源驗證的 KB run 與 candidate bundle 分別位於 `evaluation-runs/kb-cdc/snapshot-20261209-verified/` 與 `evaluation-runs/interview-knowledge/snapshot-20261209-verified/`。KB 為 119 documents、119 needs_review、0 ready、0 chunks、0 rejected；quality flags 包含 rights_unknown 119、stale 112、time_sensitive 58、attachment_dependency 1。這代表內容仍需來源/KB 層處理，candidate 沒有可供 live 使用的 approved source；資料已抓取和快照驗證不等於重用權利或醫療內容獲核准。細節見 [CDC pipeline run report](../reports/cdc-knowledge-pipeline-20261209.md)。

## Commit 6 驗收紀錄

測試固定使用 `as_of=2026-11-22`。CDC CLI 測試對 119 筆輸入逐筆核對，結果為 119 documents、0 rejected、0 exact duplicates、118 ready、1 needs_review、0 excluded、118 chunks；唯一 needs_review 是附件依賴項，正文提及「二者的比較請詳見下表」，因此保留文件但不產生 chunk。build 前後比對 `qa.jsonl`、manifest 與 raw snapshot 樹的 bytes hash，未改變來源資料。CDC 測試採 `intended_use=e2e_test_only` 及測試用 allowed 決策；這是 pipeline fixture 設定，不代表真實重用授權。

混合來源 CLI 測試以 CDC、專案撰寫 generic fixture 與 unknown-rights fixture 合併：121 input documents，119 ready 輸出文件／chunks，2 筆 quarantine（needs_review 及 rights_not_approved）。另一測試用兩個 dataset 的相同 clean content 驗證保留兩個 document ID、報告一個 cross-source group、exact duplicate count 為零；反轉輸入順序後，資料檔、quality report 與非時間欄位 manifest 一致。

負面 E2E 測試驗證同 ID 版本／metadata 衝突、strict merge 錯誤診斷、既存輸出保護、重算 canonical bytes 與 output hashes 後的 chunk/document/report/config 語義竄改、review 證據合併與 hash，以及來源／版本變更使舊 review 失效、prohibited 不可由 approved 繞過。完整 pytest 為 **384 passed、1 skipped，9.07 秒**；唯一 skip 是需明確 opt-in 並載入 pinned model 的真實模型 smoke test。端到端 run 均在 pytest 暫存目錄建立，未將生成資料留在版本庫。
