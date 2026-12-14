# Fixed-script 48 補充資料

## 單場補跑對照

| 項目 | 原失敗 | 診斷補跑 |
| --- | --- | --- |
| 執行 | `fa8c2d48-dc53-4043-b08b-3082d1534122`；`92722d9e-9e50-4adf-9aff-5745492ab9d2` | `868ae09f-94c8-4cc4-97fa-ea6ac8b65ac4`；`daaa10b2-25d2-4414-b34d-190f4b51c785` |
| 結果與摘要 | HTTP 400 BadRequestError，extract 階段失敗；summary `failed`，未交付 | completed；summary `succeeded`，5 個 summary claims |
| 流程 | extract 5 / generate 4 / control 4；未 finalize | extract 5 / generate 5 / control 5 / finalize 1 |
| 呼叫數 | 13 | 16（含 finalize） |
| Token input + output | 259,104 + 7,321 = 266,425；1 次失敗 usage 未報 token | 390,129 + 9,768 = 399,897；16/16 列完整 |
| Session elapsed | 54.142s | 69.602s |
| 未快取 token 估價 | $0.0295709（漏報 1 次，為已報 tokens 的部分估算） | $0.0438969 |
| 本地預留 | $0.13 | $0.16 |

費用估值依相同既有 pricing basis、以回報 token 按未快取單價估算；local reservation 也只是 runner 預留值。兩者都不是實際帳款。原失敗 run 有一列 provider failure 未回報 token；補跑 16 列 token 完整。原失敗紀錄仍保存在 raw 與 all-consumed。

## 統計對照

摘要交付率、訪談完成率與揭露完成率以 attempted sessions 為分母；all-consumed 另列 skipped。早停場次仍獨立列計，不重分類。

| 統計範圍 | 場次列數 | 已嘗試 / 跳過 | API 嘗試 | 摘要交付 | 訪談完成 | 揭露完成 | 早停 | 漏報 token 列 | Input tokens | Output tokens | 回報合計 | 未快取估價* | 本地預留 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原 selected 48 | 48 | 48 / 0 | 359 | 47/48 (97.92%) | 41/48 (85.42%) | 42/48 (87.50%) | 6 | 1 | 5,834,294 | 164,772 | 5,999,066 | $0.6658154 | $3.59 |
| 補跑替換後 selected 48 | 48 | 48 / 0 | 362 | 48/48 (100.00%) | 42/48 (87.50%) | 42/48 (87.50%) | 6 | 0 | 5,965,319 | 167,219 | 6,132,538 | $0.6801414 | $3.62 |
| 原 all-consumed | 65 | 49 / 16 | 367 | 47/49 (95.92%) | 41/49 (83.67%) | 43/49 (87.76%) | 6 | 2 | 5,951,859 | 168,491 | 6,120,350 | $0.6794314 | $3.67 |
| 保留舊失敗並加入補跑 | 66 | 50 / 16 | 383 | 48/50 (96.00%) | 42/50 (84.00%) | 44/50 (88.00%) | 6 | 2 | 6,341,988 | 178,259 | 6,520,247 | $0.7233283 | $3.83 |

* 未快取估價僅按已回報 input/output token 估算。原 selected 的一列漏報由替換後成功 run 補齊，因此替換 selected 的 token usage count 完整；all-consumed 保留兩個歷史漏報列。所有 cohort 的 `actual_invoice_cost_usd` 均為 null，實際費用不明。

## 可比性與限制

- 相同：model `gpt-6-luna`（run config）、v4 manifest `6e0162c89869baca85d9b39d5ee6f83d72f87ccf8ddc750d00b7e095a6c5d9ce`、全部資料集檔案 hash、knowledge bundle、prompt hashes、contracts、config（SHA-256 `4c4749bb15b05cb73e82b47833aa18d6ae09341339f62db15ea0ff6a555fc129`）。config 檔本身沒有 dataset hash；每個 run 分別記錄資料集 manifest 和 file hashes。
- Runtime 不同：原 Git SHA `839f2c29dca2fd1a0ab752a39ccd673933c65edb`、source SHA `ae1c1550a81e7d4437207426360dcfbe9e418bfc3c418a8c4381ae80a2560ef9`、dirty `True`；補跑 Git SHA `28fe6c9119ff9a426d19a977dc4b78908bb78d2d`、source SHA `f3144b5b09e58418a80da043298d2d96e04b7d09c2e7235f9921a8d947260fd9`、dirty `True`。
- Runtime fingerprint 涵蓋 111 個實驗程式檔：`src/**/*.py` 與 `scripts/*interview*.py`，依排序後相對路徑和原始 bytes 計算。兩個 Git revision 之間，此範圍的 tracked files 沒有 diff；但兩次工作樹皆標記 dirty，舊執行的 dirty 工作樹快照不可得。實測 source hash 不同，無法證明兩次執行內容完全相同，差異原因未確認。
- 兩個 run 未記錄可驗證的 effective API base URL、process environment 或 timeout/retry 實際值；不據此聲稱這些環境條件完全相同。
- 結論僅為：**本次補跑未重現先前 HTTP 400；根因未確認。** 此單場結果不能代表其他場次或模型品質。

## 檔案與人工評閱進度

- `researcher-only/raw/diagnostic-DEV-002-B-distributed-20261214-184318.json` 是補跑 run 的 byte-exact 複本；原 48 場統計/raw/workbooks/transcripts 保持原 bytes。
- `researcher-only/statistics.json` 保存原 baseline 和 replacement-adjusted selected 48 / all-consumed 分層統計；`comparison.json` 保存兩次 run、版本、usage與可比性；`reviewer-mapping.json` 僅供研究者解盲。
- `reviewer-1/` 的 R18 transcript/workbook 更新為補跑內容；其餘 23 場保留原 bytes。`reviewer-2/` 24 transcripts 與 workbook 均保留原 bytes。每位評閱者各 24 transcripts 和 26-sheet workbook。評分輸入均保持原有空白；未代填評分。若已開始人工評閱，請以 supplement packet 中 R18 作為此條件的補充版本，保留其他已完成評分和評語。
- Reviewer 交付目錄：`supplement/reviewer-1/`、`supplement/reviewer-2/`；解盲資料不得與 reviewer packet 一同交付。

## 驗收與重跑界線

對現有封存執行唯讀驗收（不重跑訪談、不改封存）：

```powershell
.\.venv\Scripts\python.exe tools/verify_interview_archive_48.py --archive-dir evaluation-results/fixed-script-48
powershell -ExecutionPolicy Bypass -File tests/verify_interview_review_xlsx_artifacts.ps1 -ArtifactsRoot evaluation-results\fixed-script-48\supplement
```

封存前的產製器 `tools/build_interview_reliability_48_supplement.py` 需要 Excel agent 產出的 reviewer preview，並只接受新的 `--output-dir`；不會覆寫已存在的 preview。封存後使用上列 read-only verifier，不要把產製命令當成驗收或指向既有正式目錄。
