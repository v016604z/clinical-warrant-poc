# 八案固定揭露研究

本頁說明固定腳本研究設計、封存結果和驗收界線。案例是合成開發材料，研究參考不是臨床金標。

## 設計與來源

完整 v4 資料包位於 [`evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases/`](../../evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases/)，包含 8 案 × 集中／分散兩種揭露順序 × A、A+、B 三組，共 48 個條件。同一案例及揭露順序下，三組使用相同固定訊息、模型與設定；組別流程不同。封存不是完整 v4 矩陣：原始 24 場取自 v3 的 DEV-003、005、006、007，新增 24 場取自 v4 的 DEV-001、002、004、008，兩批資料來源分別鎖定。

封存模型為 `gpt-6-luna`。A、A+ 使用 `interview-prompts.v4`；B 使用 `interview-prompts.v7`，增加結構化抽取與來源控制。封存提示版本和雜湊見[原始封存來源紀錄](../../evaluation-results/fixed-script-48/researcher-only/integration.json)及[補充比較紀錄](../../evaluation-results/fixed-script-48/supplement/researcher-only/comparison.json)。相同提示雜湊不代表兩次執行的程式內容相同；兩次執行均標記工作樹有未提交變更，runtime source hash 不同，舊工作樹快照不可得，差異原因未確認。歷史資料與執行鎖仍須完整核對，不得以新雜湊放寬。

v4 知識來源包含 4 筆 CDC 一般衛教來源、0 條規則，限制為來源記載的用途；原始品質標記及有限範圍的來源檢視紀錄均保留。這不等同臨床人員審查，也不支持個人化風險、檢驗、治療或預後判斷。來源關係見[資料來源與隔離設計](../design/interview-development-dataset.md)。

## 原始與補充結果

下表摘要、訪談及揭露完成率均以已嘗試場次為分母。早停另外計數；補充列是以成功診斷場次替換原失敗場次的分析，不覆寫原始 48 場。

| 分析範圍 | API 呼叫次數 | 摘要交付 | 訪談完成 | 揭露完成 | 早停 | 失敗 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原始 48 場 | 359 | 47/48 | 41/48 | 42/48 | 6 | 1 |
| 補充替換後 48 場 | 362 | 48/48 | 42/48 | 42/48 | 6 | 0 |

原完整排程統計為 65 筆、49 場已嘗試、16 場略過及 367 次呼叫；加入補跑後為 66 筆、50 場已嘗試、16 場略過及 383 次呼叫。略過場次不納入完成率分母。詳細 token、漏報列、單場耗時與估價欄位見[原始統計](../../evaluation-results/fixed-script-48/researcher-only/statistics.json)、[補充統計](../../evaluation-results/fixed-script-48/supplement/researcher-only/statistics.json)及[補充比較說明](../../evaluation-results/fixed-script-48/supplement/README.md)。估價不是實際帳款，供應商帳單資料未知。

原 `DEV-002/B/distributed` 以 HTTP 400 失敗，摘要未交付；診斷補跑完成並交付摘要。因此只能說本次未重現 HTTP 400，根因未確認。兩次執行的設定與資料條件可由上述比較紀錄核對；實驗程式檔案雜湊不同，不能證明執行內容完全相同。

## 盲評材料與進度

封存原始版本的兩本評閱活頁簿是空白版。現行工作樹中的 `supplement/reviewer-2/reviewer-2-blank-review.xlsx` 已保存人工評閱進度；勿覆寫或以它重建檔案清單。只讀驗證原始空白活頁簿時，應由固定 Git commit `14d33516e42d2828b73c9c778648dba42dd9e94c` 匯出原件，再檢查。兩位評閱者各有 24 份逐字稿和一份 26 工作表活頁簿；補充包只更新評閱者 1 的 R18，其他內容依補充封存說明保存。解盲資料位於 `researcher-only/`，不得與評閱材料一起交付。封存統計未包含四項人工評分結果。

## 唯讀驗收

從 repository 根目錄以固定 commit 匯出封存到新的暫存目錄，再執行唯讀驗收。命令不讀取或改動工作樹中的評閱進度。固定 Git blob 以 SHA-256 `56ad1c8a0193d0d6c292eb6d3f5fe7898650fa131cc2957f58cb025a839780a0` 鎖定 handoff ZIP；未提供 `--handoff-zip` 時，驗收器直接由 Git 物件讀取，不要求工作樹保留 ZIP。

```powershell
$gitArchiveRoot = Join-Path $env:TEMP ('clinical-warrant-fixed48-baseline-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $gitArchiveRoot | Out-Null
$zip = Join-Path $gitArchiveRoot 'fixed-script-48.zip'
git archive --format=zip --output=$zip 14d33516e42d2828b73c9c778648dba42dd9e94c -- evaluation-results/fixed-script-48
Expand-Archive -LiteralPath $zip -DestinationPath $gitArchiveRoot
$archive = Join-Path $gitArchiveRoot 'evaluation-results/fixed-script-48'
& .\.venv\Scripts\python.exe tools\verify_interview_archive_48.py --archive-dir $archive --v3-runtime-dir runtime-data\interview-reliability-24-20261214-010147 --v4-runtime-dir runtime-data\interview-reliability-v4-live-20261214-01 --v4-dataset-dir evaluation\interview\development\dev_hiv_interview_v4_fixed_script_8cases
```

驗收需要 Python 3.10 以上、Git 命令列工具、本機 Git 物件資料庫中的固定版本及 ZIP 來源，以及命令列出的執行記錄和資料包。正式封存只執行唯讀驗收；產製器與重跑命令見[封存說明](../../evaluation-results/fixed-script-48/README.md)。
