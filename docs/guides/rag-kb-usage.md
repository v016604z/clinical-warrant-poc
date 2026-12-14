# RAG Knowledge Base 使用與驗收

此文件說明本機 Knowledge Base 的 build、檢查、來源審查及 Interview Knowledge Bundle 發布流程。來源、文件與區塊資料契約見[資料契約 v1](../design/rag-kb-schema.md)。

## 建置 CDC 快照

已封存的 [CDC 快照](../../data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/) 包含 QA、原始 HTML 與 manifest。以下命令只讀取本機檔案，更新資料請依[資料蒐集指南](data-collection.md)另建快照。若出現 `CDC source evidence hash mismatch`，請核對原始 HTML 位元組及換行與 manifest 是否一致。此時建置會停止，請保留既有雜湊，使用能通過驗證的原始快照。`--as-of` 與 `--stale-after-days` 必填；`--usage-decision` 必須依目標用途與來源證據判定。若尚未確認，使用 `unknown`，文件會保留並依品質結果隔離。

```powershell
.\.venv\Scripts\clinical-warrant.exe kb build --adapter cdc_qa --source-root data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209 --input data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/qa.jsonl --output-dir evaluation-runs/kb-cdc/example-20261209 --intended-use local_reference --usage-decision unknown --as-of 2026-12-09 --stale-after-days 1095
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-cdc/example-20261209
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

將上方 JSON 內容以 UTF-8 存成 repository 根目錄的 `rights.json`，再執行下列命令。命令中的 `--output-dir` 都是範例路徑；執行前請確認該路徑不存在，或換成新的 run 目錄。

```powershell
.\.venv\Scripts\clinical-warrant.exe kb build --adapter generic_jsonl --input tests/fixtures/kb_generic.jsonl --output-dir evaluation-runs/kb-generic --dataset-id example_articles --attribution "Example Publisher" --rights-config rights.json --as-of 2026-11-22 --stale-after-days 1095
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-generic
.\.venv\Scripts\clinical-warrant.exe kb merge --inputs evaluation-runs/kb-cdc/example-20261209 evaluation-runs/kb-generic --output-dir evaluation-runs/kb-merged
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-merged
```

輸出目錄必須不存在；build/merge 不會覆寫既有 run。`--strict` 預設為 false；啟用後，任何 error issue 或 rejected row 都會使操作非零失敗。失敗診斷目錄含 `failure.json`、`issues.jsonl`、`rejected.jsonl`，不含成功 manifest；非 strict 可發布有效剩餘資料，但報告仍會列出拒收與隔離。

人工審查紀錄由受信任的審查流程提供，不是此 CLI 的審查介面。每行格式如下，`review_ref` 是同一 run 中的邏輯參照鍵：

```json
{"review_ref":"review:example","record":{"document_id":"example_articles:article-1","document_version":"sha256:<64 lowercase hex>","source_fingerprint":"<64 lowercase hex>","flags":[],"decision":"approved","reviewer":"Reviewer name","reviewed_at_utc":"2026-11-22T00:00:00Z","reason":"Reviewed for the recorded intended use."}}
```

Run 驗證會核對 review ref、文件版本、來源指紋、決策與 flags；改變內容、來源或用途後，舊審查不可沿用。`approved` 不能覆蓋 `usage_decision="prohibited"`。quality flags 只描述資料與來源完整性，不代表臨床正確性審核。

上述 `reviews.jsonl` 是 Knowledge Base 文件品質審查紀錄。Bundle 發布使用另一份逐來源範圍與重用權利審查 JSONL；兩種審查對象和欄位不同，不可互相代替。

## Interview Knowledge Bundle 發布與版本鎖定

整合 crawler 會在候選目錄產生 `knowledge_bundle.candidate.json`、`review_queue.jsonl`、`coverage_report.json` 與 `provenance_manifest.json`。候選來源的 `status` 為 `candidate`、`scope_classification` 為 `pending_review`、`allowed_uses` 為空，不能用於 live interview。人工逐來源核對原文、日期、用途、重用權利、附件與限制後，填妥 review JSONL：`scope_review` 要選 `general_education`、`conditional_information` 或 `out_of_scope`，並填寫 `scope_basis`、完成 `scope_classification_verified`。只有明確核對為 `general_education` 且完成全部檢核的來源會進入已發布來源清單；其餘審查仍保存在 `review_records.jsonl` 稽核檔，不會成為 runtime 來源。重用權利必須有明確決策與 `rights_review.basis`，不能從 KB 的 `usage_decision=unknown` 自動推出允許。

```powershell
python -m clinical_warrant.modules.knowledge_base.bundle_exporter publish-reviewed `
  --candidate-dir docs/reviews/cdc-faq-dev8-release-20261212/inputs/candidate `
  --reviews-jsonl docs/reviews/cdc-faq-dev8-release-20261212/review_queue.reviewed.jsonl `
  --output-dir evaluation-runs/interview-knowledge/replay-20261215 `
  --reviewer "Reviewer name"
```

發布輸出目錄必須是新路徑；上例是重播範例，若該目錄已存在，請另選一個尚不存在的路徑。已核准的參考結果與可重播命令見 [CDC FAQ DEV-8 release audit](../reviews/cdc-faq-dev8-release-20261212/README.md)。

發布程式只輸出被核准的一般衛教來源，並以核准來源與 review records 計出新的非空 `version`；發布 manifest 同時記錄 candidate、published bundle 與 review records 的 hash。內容變更會使舊審查失效。逐來源完成全部 review checks、確認日期與用途、提供 `rights_review` 決策/依據及非空 `reason`、`scope_basis` 後，Bundle 發布可對 `rights_unknown`、`staleness_review`、`time_sensitive` 做此用途限定的明確人工解決；時間相關理由必須引用來源所載更新日期，並說明依據的 current guidance、current guideline、current policy 或 currency。核准來源會保留 `review_resolution`，其中記下被解決 flags、審查者、時間、理由、scope basis 與原始 KB quality。這不會改寫 KB run 原有 flags，也不會自動代表醫療內容已由臨床專家核實。

未知更新日期仍維持 null 並阻止核准；`attachment_dependency`、parser 或 snapshot 未驗證等其他 quality flags 仍阻止 Bundle 發布。專案目前沒有獨立的 KB quality review CLI；這些 flags 必須依來源證據修正原始輸入或 parser/快照驗證問題，然後以新路徑重跑 KB build 和 validate。不能手動改寫生成的 KB JSONL，也不能用 Bundle review 覆蓋未解決的 KB flags。明確 `prohibited` 的重用權利不能發布。`approved` 僅表示該來源已通過記錄在案的來源、範圍與用途審查；規則仍為空，除非另有具證據的規則審查。

要把已發布 Bundle 接到開發實驗，從目前保留的 CDC development package 建立新目錄，不要改寫來源 package。鎖定命令會複製原 package、載入已發布 Bundle、更新 `manifest.json` 的版本與 SHA-256，再重新載入驗證；同一資料包的 A、A+、B 都從同一份 Bundle 提供衛教來源。已移除的 `dev_hiv_interview_v1` 不再是可用輸入；此處使用的來源是另一版本，不能當作 v1 的重建。

下列 `dev_hiv_interview_v3_cdc_20261215` 僅是新輸出資料包的示範名稱，不是既有封存的 v3，也不是重現既有研究所需的步驟。只有明確要產生新的資料包時才執行；目標路徑必須不存在。

```powershell
python tools/lock_interview_knowledge_bundle.py `
  --source-dataset evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212 `
  --bundle docs/reviews/cdc-faq-dev8-release-20261212/knowledge_bundle.json `
  --output-dir evaluation/interview/development/dev_hiv_interview_v3_cdc_20261215
```

目標資料包必須是新路徑；輸出 Manifest 會保存 Bundle `version`、檔案 SHA-256 與來源資料包 Manifest SHA-256，Runner 的 run record 也會記錄該 Manifest hash 及所有檔案 hash。已宣告 status 的 Bundle 只有 `approved` 可供 live run；candidate、awaiting、未知或 null status、未核准來源、空 `allowed_uses` 與不符合現有 `evaluate_rule` 契約的規則都會在建立 run 檔前被拒絕。舊資料包未宣告 Bundle status 仍可重現舊工程流程；dry-run 也保留舊資料包的離線驗證行為。

上述 SHA-256 只鎖定實驗輸入內容，不能證明醫療內容安全或具臨床效力。A/A+/B 共用同一已核准公開內容；B 額外執行結構化事實與規則檢核，不會獲得較多來源知識。

### 2026-12-09 實際蒐集結果

2026-12-09 快照有 119 筆 FAQ。初始 KB run 為 119 documents、119 needs_review、0 ready、0 chunks、0 rejected；flags 包含 rights_unknown 119、staleness_review 112、time_sensitive 58、attachment_dependency 1。初始 119 筆 candidate 的 `allowed_uses` 都是空陣列，`rules` 也是空陣列；該 candidate 未經核准，不能供 live 使用。

之後的逐來源審查只核准 FAQ-02、FAQ-08、FAQ-09、FAQ-10 用於一般衛教，發布的 Bundle 有 4 個來源、0 條規則。其餘 115 筆不在 Bundle。發布審查為該用途記錄來源範圍及重用權利依據，並在 Bundle 中保留來源原有 KB quality 與 rights 欄位；它不會改寫原 KB run 的 flags，也不代表臨床專家已核實內容。這項來源審查與 18 組案例—FAQ 人工共識是不同證據，不應混為同一種核准。資料已抓取和快照驗證本身也不等於重用權利或醫療內容獲核准。詳情見 [CDC pipeline run report](../reports/cdc-knowledge-pipeline-20261209.md) 與 [來源審查 release audit](../reviews/cdc-faq-dev8-release-20261212/README.md)。

## 離線驗證

以下測試會在暫存目錄以本機 HTML 測試資料驗證來源檢查、KB 建置與 Bundle 匯出。另需以實際快照執行上述建置指令，才能確認該份快照的完整性。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_kb_cli.py tests/test_kb_cdc_e2e.py
```
