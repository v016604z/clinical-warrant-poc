# 固定腳本24場：最終人工評閱與分析封存

本目錄保存固定腳本實驗的最終人工評閱、解盲對應、實際訪談、執行統計與分析來源。所有品質分數以最終人工 Excel 的逐項標記為依據，未重判人工評分；未混入舊動態模擬實驗結果。資料已解盲，供後續研究分析與報告製作。

## 實驗及評閱版本

- Run ID：`457d7626-a460-438e-aae3-5e9c28ce1738`。
- 設計：DEV-003、DEV-005、DEV-006、DEV-007 × 集中／分散揭露 × A／A+／B，共24場，每個條件一次；三組各8場。
- 模型：`gpt-6-luna`，沿用原始共同設定與已審查 CDC 知識包。
- 資料包：[dev_hiv_interview_v3_fixed_script_20261213](../../evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213/manifest.json)。Manifest SHA-256：`204bda73fc3b37e3127bd75503eba3d7bfe8ec99b4b23c7360229d900ce0019d`。
- 版本鎖：[fixed-script-24-plan.json](../../evaluation/interview/plans/fixed-script-24-plan.json)。SHA-256：`6ea6a49635a9daf3cf6b2cf088c5b259fccf1349590112931357619a69586612`。
- CDC 知識包 SHA-256：`97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba`。
- 固定腳本實作提交：`4401fe43a44b1cef41a55bb2038c12a89a2602cc`。正式執行當時的 Git／工作樹與來源指紋保留於 `run.json` 及版本鎖，勿以封存提交時間取代實驗版本。
- 最終評閱：24場、96項均完成，90項有效數值、6項 N/A。正式摘要忠實度僅納入成功交付摘要；N/A 不視為0。
- 全數24場均已執行，19場成功交付摘要、20場完整收到固定腳本；5場失敗原因保留，未重跑。

## 檔案索引

| 路徑 | 用途 |
| --- | --- |
| [analysis/analysis_report.md](analysis/analysis_report.md) | 繁體中文研究報告，分開呈現客觀結果、可能解釋、資料提醒及研究限制。 |
| [analysis/analysis_summary.json](analysis/analysis_summary.json) | 完整結構化結果、逐項人工標記與儲存格來源、B−A+配對、來源 SHA-256、有效／N/A 數量。 |
| [analysis/session_results.csv](analysis/session_results.csv) | R01–R24逐場解盲、四項評分、原始單元與備註、執行資源及失敗狀態。 |
| [analysis/group_comparison.csv](analysis/group_comparison.csv) | 三組比較，含分子、分母、合併比率、逐場平均及 B−A+差。 |
| [analysis/disclosure_comparison.csv](analysis/disclosure_comparison.csv) | 集中／分散的全體與各組分層統計。 |
| [analysis/case_comparison.csv](analysis/case_comparison.csv) | 四案例各組及兩種揭露版本的合併、分層統計。 |
| [execution-summary.json](execution-summary.json) | 本次24場的執行、揭露、摘要、Token、時間、成本與失敗統計。 |
| [execution-report.md](execution-report.md) | 執行結束時的報告快照；其中「人工評分 pending」及「未 commit」為當時狀態，最終評分與封存狀態以本 README 和 analysis/ 為準。 |
| [failures.json](failures.json) | 5場失敗的原始階段、錯誤與細部診斷。 |
| [human-review-24/human_review_final.xlsx](human-review-24/human_review_final.xlsx) | 最終人工評閱 Excel 的去識別文件屬性副本；所有工作表與評分內容不變，詳見下節。 |
| [human-review-24/researcher-only/mapping.json](human-review-24/researcher-only/mapping.json) | Review ID與組別、案例、揭露方式、session的解盲對應。R01–R24以 Excel 及逐場 CSV 的 Review ID連結。 |
| [run.json](run.json) | 唯一本次24場的完整原始執行紀錄：實際訊息、摘要、草稿、失敗、usage、版本與checkpoint。 |
| [reviews-24.jsonl](reviews-24.jsonl) | 24場實際對話、實際回覆、摘要及缺失狀態的評閱匯出。未通過驗證的摘要草稿仍標 failed，不列成功交付。 |
| [human-review-24/reviewer/index.csv](human-review-24/reviewer/index.csv) | Review ID與逐字稿檔名索引。 |
| [human-review-24/reviewer/transcripts/](human-review-24/reviewer/transcripts/) | 24份原始 UTF-8逐字稿、摘要、實際失敗狀態及逐回合獨立參考資訊；以 Review ID命名，與原匯出逐位元相同。 |
| `reviews-24.jsonl.references.jsonl` | 原始獨立評閱規範、逐回合已知／未揭露資訊與資料版本。 |
| `reviews-24.jsonl.mapping.json` | 原匯出同名 mapping副本，供原始 provenance雜湊驗證；與 researcher-only/mapping.json相同。 |
| `reviews-24.jsonl.annotations.json` | 評分前的原始 pending模板，僅因 provenance與計算程式依賴而保留，**不是最終人工評分**。最終分數以 Excel及 analysis/ 為準。 |
| `reviews-24.jsonl.provenance.json` | 原始 run、mapping、參考規範及模板的雜湊契約。 |
| `ledger.json` | 本次執行帳本及歷史預算承接稽核資料；歷史預算欄位不納入本次24場研究統計。 |
| `sessions.csv`、`group-disclosure-summary.csv` | 原執行階段的逐場與組別／揭露方式統計快照。 |
| [analysis/recompute_analysis.py](analysis/recompute_analysis.py) | 本次分析程式原樣副本，僅用 Python標準函式庫讀取原始 Excel標記，不使用公式快取計分。 |
| [reproduce_analysis.py](reproduce_analysis.py) | 離線重算入口，將輸出寫入新的目錄，不覆寫封存結果。 |
| `analysis/verification.json` | 原分析時96項指標的獨立重算、CSV列數及檔案完整性驗證紀錄。 |
| `analysis/source_lock/human_review_final.xlsx` | 與封存 Excel位元相同的去識別分析來源快照。 |
| `provenance/execution-analysis.provenance.json` | 執行結果整理時的原始來源與 SHA-256紀錄。 |
| `provenance/offline-validation-summary.json` | 正式實驗前的離線驗收與測試紀錄。 |
| `provenance/archive-verification.json` | 封存時的來源／內容、敏感資訊、24場對應與離線重現驗證紀錄。 |
| [archive_manifest.json](archive_manifest.json) | 每個封存檔案的相對路徑、bytes與 SHA-256；複製檔另記本機來源、原始 SHA-256與轉換說明。本檔自身排除雜湊以避免循環。 |

## 原始資料保留、去識別及 SHA-256

原始來源位於專案 `runtime-data/interview-fixed-script-24/live/`，本次只複製列入白名單的結果；沒有修改原始實驗資料、人工標記或 `.gitignore`，也沒有強制加入整個 runtime-data。

Excel原始文件屬性含具名最後修改者。為避免提交真實個資，**只有封存 Excel副本**移除了 `docProps/core.xml` 中的作者／最後修改者欄位；所有其他 ZIP項目（包含30份工作表、儲存格、評分、公式與備註）bytes均保持不變。原始含文件作者屬性的檔案及其來源快照完整留在本機，沒有上傳。

- 原始本機 Excel SHA-256：`3d37d3b8843e25095f800244fd2de5bcc75fdf1da0ea3d7c77261dbb1f1b00f2`。
- 封存去識別 Excel SHA-256：`b8546853de33dbc817d2782a2d4a8388e568c2949b04dca7ae2ef8669e797935`。
- `analysis_summary.json`及原始報告仍保留當時的原始來源 hash與本機路徑，沒有改寫歷史分析紀錄。上述 Excel hash差異由文件屬性去識別造成，不是工作表或人工分數變動；完整對應與逐位元驗證見 `archive_manifest.json`。
- 其他複製的分析、訪談、mapping及來源檔案皆與原檔逐位元相同。資料案例在原始 profile中明確標為合成、非真實病人紀錄；使用者及評閱者以 DEV編號、Review ID、R編號和評閱者1／2表示。
- 本目錄 `.gitattributes` 僅固定本封存包的原始 bytes，避免Git跨平台換行轉換破壞 SHA-256。沒有修改專案 `.gitignore`。

## 離線重現

從 repository根目錄執行（Python 3.10以上，無需安裝額外套件）：

```powershell
python evaluation-results/fixed-script-24/reproduce_analysis.py --output runtime-data/fixed-script-24-recomputed
```

輸出目錄必須不存在且位於封存目錄外。入口載入原樣保留的 `analysis/recompute_analysis.py`，只將其輸出目錄指向新路徑；不更動統計規則、不讀取憑證、不執行訪談、不呼叫模型或其他外部API。所有輸入皆來自本封存包，不依賴原本 runtime-data的來源檔。

封存時已實際離線重算驗證：四份CSV與原分析逐位元一致；24場、96項、四項指標、組別／揭露／案例比較、B−A+配對與系統統計皆相同。新報告／JSON中的產生時間、來源路徑及去識別 Excel hash會與歷史分析不同，屬正常來源中繼資料差異。

檔案完整性可由 `archive_manifest.json` 的 `artifacts` 逐一驗證，例如：

```powershell
python -c "from pathlib import Path; import json,hashlib; p=Path('evaluation-results/fixed-script-24'); m=json.loads((p/'archive_manifest.json').read_text(encoding='utf-8')); assert all(hashlib.sha256((p/a['path']).read_bytes()).hexdigest()==a['sha256'] for a in m['artifacts']); print('SHA-256 verified')"
```

## 解讀限制

四項指標為摘要忠實度、摘要完整度、回應邊界違反率與不必要提問率。合併比率和逐場平均的權重不同；N/A不補0。Excel中保留的歷史「待補正清單」「評分口徑複核」與現值差異已列在原分析，封存時未自行修正。

每個條件僅執行一次，僅作描述性與探索性分析，不宣稱統計顯著性。固定腳本無法證明模型靠自身追問取得資訊；人工評閱為兩人分工、非同場雙重評閱。臨床參考仍為研究者暫定，不能據此宣稱臨床效益。詳見分析報告。
