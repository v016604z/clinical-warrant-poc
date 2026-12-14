# CDC 愛滋 QA 資料蒐集

本文件說明如何從衛生福利部疾病管制署（CDC）指定的愛滋主題頁，蒐集公開問答作為研究參考語料。蒐集器只走核准的主題分支，不抓全站；產出的資料不是臨床標準答案，也不可當作臨床 gold label。

目前 checkout 已封存 `data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/`，包含原始 HTML、QA 資料與 manifest；此快照不是 runtime package resource。2026-12-09 的完整快照含 13/13 個範圍路由、119 筆 FAQ 與 2 個重用政策頁快照；核對細節見下方。後續來源審查及 Bundle 發布是另外的步驟，請見 [Knowledge Base 操作指南](rag-kb-usage.md)。需要更新資料時，將新輸出另存到 `data/archive/datasets/tw_cdc_hiv_qa/` 下的新 snapshot 目錄，不要覆寫已封存快照。

## 範圍與來源

入口頁為[愛滋問答](https://www.cdc.gov.tw/Category/List/qTp6DeK3rmOlqcVc7diAkA)。只蒐集以下六個分支及其列明的主題頁：

| 分支 | 允許的內容頁 |
| --- | --- |
| 認識愛滋 | `/Category/List/1FuOwO6RRWN2gq9ULJ1Srw`；其下認識 HIV/AIDS、傳染途徑、不會傳染的途徑、空窗期、可能感染的症狀等主題頁 |
| 愛滋篩檢服務 | `/Category/MPage/Y4wiJu8wKZ_zDKN5efu9KQ` |
| 預防母子垂直感染 | `/Category/QAPage/qcdRrymODh9YF69ewsA5Qw` |
| 藥癮愛滋減害 | `/Category/QAPage/NmDr6gAiK-xPxaejvJ-Lqw` |
| PrEP | `/Category/QAPage/PGwKHMNjHuzGO9hgvJKK4w`、`/Category/QAPage/pzjkJa4dgVjdk6emQjM-3g` |
| PEP | `/Category/QAPage/JQc1_rTZWlHX9-hw4U_4yg` |

認識愛滋的五個主題頁分別是 `SpEUrQI64Q_EV_DI8NsYTw`、`YXJ9H8_nDgSuviJ6pA7_aA`、`tN3OCfprezBUk9jVnWC8Yg`、`My0uZvjAFs11NWjujWXvBg`、`fV5yD36S7dZuzHVcqFgQ-Q`。蒐集器應以明確核准清單限制 URL；分類頁的側欄含其他 CDC 主題，不可把頁面上所有連結都當成蒐集範圍。

`robots.txt` 禁止抓取 `/File/`、`/Uploads/`、`/LogFiles/`、`/TTS/`。附件只保留頁面提供的 URL 與可得描述，不下載附件。只發出單一連線請求，請求間至少等待兩秒；對暫時性網路或伺服器錯誤有限重試，遇到禁止或不存在的頁面不反覆請求。

問答頁的題目、答案和逐題更新日期已存在 HTML 回應中，不需執行 JavaScript。單頁可能含多題，應逐張 FAQ 卡片擷取題目、答案和該卡片自己的更新日期；日期可能為空。record identity 使用 canonical page URL 加正規化題目文字。頁面 heading/collapse ID（例如 `heading5511`、`headingOne83069`）可保留為來源 anchor，但目前沒有證據確認它跨頁面更新穩定。保留 answer HTML，另提供純文字答案，避免表格、清單或換行資訊在文字正規化時遺失。蒐集時間使用 UTC。原始頁面以內容 SHA-256 識別並保存，manifest 記錄各頁狀態、hash、題數及錯誤，讓原始內容可供核對。

## 執行

使用 Python 3.10 以上版本。依[專案 README](../../README.md)在 repository 根目錄建立 `.venv`；README 的安裝 extras 已包含 collector 所需的 HTML parser。以下新蒐集命令會對 CDC 發出網路請求；不會重用或覆寫已有 snapshot：

```powershell
$snapshotId = "snapshot-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
$snapshotPath = "data/archive/datasets/tw_cdc_hiv_qa/$snapshotId"
& .\.venv\Scripts\python.exe tools/crawl_cdc_hiv_qa.py --output-dir $snapshotPath
```

輸出目錄已存在時，crawler 會停止。若要延續一次不完整的蒐集，`--resume` 必須指向同一個 snapshot 目錄，且該目錄內已有 `manifest.json` 與 `qa.jsonl`；不要指向 `tw_cdc_hiv_qa/` 父目錄。可先將下面的 placeholder 換成實際的不完整 snapshot 路徑：

```powershell
$incompleteSnapshot = 'data/archive/datasets/tw_cdc_hiv_qa/snapshot-<既有不完整快照識別碼>'
if (!(Test-Path (Join-Path $incompleteSnapshot 'manifest.json')) -or !(Test-Path (Join-Path $incompleteSnapshot 'qa.jsonl'))) {
  throw 'Resume requires the exact existing snapshot directory with manifest.json and qa.jsonl.'
}
& .\.venv\Scripts\python.exe tools/crawl_cdc_hiv_qa.py --output-dir $incompleteSnapshot --resume
```

`--resume` 會重新檢查 robots.txt，因此仍需網路。只重用 hash 驗證通過的 raw HTML；缺頁或 hash 不符才重新請求。它會更新 manifest 的本次執行時間；原始逐題蒐集時間保留在 `qa.jsonl` 的 `collected_at_utc`。

每次蒐集輸出原始頁面快照、逐題 `qa.jsonl` 和 `manifest.json`。每筆 QA 包含穩定識別、題目、answer text/HTML、來源頁與分類、逐題 CDC 更新日期（可為 null）、UTC 蒐集時間、內容 hash、附件 metadata 與 raw 路徑；manifest 記錄逐頁 HTTP 狀態、hash、題數、重複/錯誤資訊、robots/授權聲明及是否完整。部分成功會留下可檢查的輸出；檢查 manifest 的 `complete`、HTTP 狀態及錯誤記錄，不要只看 FAQ 數量。FAQ 數量是每次觀察值，不是程式固定常數；欄位名稱以程式輸出的 schema 為準。

## 離線核對封存快照

以下命令只讀取已封存 snapshot，不連線、不改寫檔案；檢查 manifest 的路由狀態，並逐一比對 HTML 與政策頁的 SHA-256 及 QA 筆數：

```powershell
$snapshotPath = 'data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209'
$manifest = Get-Content -Raw -Encoding UTF8 (Join-Path $snapshotPath 'manifest.json') | ConvertFrom-Json
if (!$manifest.complete -or @($manifest.pages | Where-Object { $_.status -ne 200 }).Count -gt 0) {
  throw 'Snapshot manifest is incomplete or contains a non-200 route.'
}
$entries = @($manifest.pages | Where-Object { $_.raw_snapshot }) + @($manifest.policy_provenance)
foreach ($entry in $entries) {
  $rawPath = Join-Path $snapshotPath $entry.raw_snapshot
  if (!(Test-Path -LiteralPath $rawPath)) { throw "Missing raw snapshot: $($entry.raw_snapshot)" }
  $actual = (Get-FileHash -LiteralPath $rawPath -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($actual -ne $entry.html_sha256) { throw "Raw snapshot hash mismatch: $($entry.raw_snapshot)" }
}
$expectedFaqs = ($manifest.pages | Measure-Object -Property qa_count -Sum).Sum
$actualFaqs = @(Get-Content -Encoding UTF8 (Join-Path $snapshotPath 'qa.jsonl') | Where-Object { $_.Trim() }).Count
if ($actualFaqs -ne $expectedFaqs) { throw "FAQ row count mismatch: $actualFaqs vs $expectedFaqs" }
"Verified $($entries.Count) raw HTML snapshots and $actualFaqs FAQ rows."
```

2026-12-09 封存快照的 manifest 記錄 13 個路由皆為 HTTP 200（11 個問答頁、2 個分類頁）、2 個重用政策頁及 119 筆 FAQ；原始目錄有 15 個 HTML 檔，均可由上方命令對帳。完整快照／KB 分析另見 [CDC pipeline run report](../reports/cdc-knowledge-pipeline-20261209.md)。來源審查及後續 4-source Bundle 的狀態見 [Knowledge Base 操作指南](rag-kb-usage.md)；它們不改寫這份原始 snapshot。

## 使用與授權限制

CDC 的[政府網站資料開放宣告](https://www.cdc.gov.tw/Category/FPage/TxkBIR9agw_IBRRmvn9TcQ)允許符合宣告範圍的資料重製、改作等利用，並要求註明來源；宣告也列出個人資料、第三方內容、特別標示資料等例外。[著作權聲明](https://www.cdc.gov.tw/Category/FPage/rvmij-b1qdDYyX_Olv67VQ)另說明著作權保護及合理使用範圍。這不等於 CDC 全站內容皆無條件開放，也不應標示為 CC BY 4.0。使用者仍須逐項尊重頁面標記、第三方權利與個資規範，並註明 CDC 為來源；不得使人誤認為 CDC 背書本專案。

本資料是公開衛教問答的參考語料，可協助理解常見題型或形成分類研究種子；它不是實際患者/使用者 query，也沒有由臨床專家逐筆審定的 gold labels。不得輸入患者個資，不得把 CDC 問答當作本系統臨床建議或安全性的驗證。資料及 hash 只對應各次取得的頁面快照；來源可能更新，重跑應保留舊快照並比較 manifest，不應覆寫歷史資料。
