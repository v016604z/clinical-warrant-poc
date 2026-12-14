# Fixed-script 48 場整合封存

本封存包含 48 個 live 條件：舊 24 場為 DEV-003/005/006/007，新 24 場為 DEV-001/002/004/008；每案各有 A、A+、B 三組與集中／分散兩種揭露版本。來源條件矩陣保留完整，包括原始 HTTP 400 失敗與訪談提早停止的場次；狀態依 run record 記錄，不以完成摘要取代訪談完成狀態。

## 盲評檔

- `reviewer-1/` 與 `reviewer-2/` 各有 24 份盲化逐字稿（`transcripts/Rxx.txt`）及其空白評分活頁簿（`reviewer-N-blank-review.xlsx`）。每本有 26 張工作表：評分說明、場次索引與 24 個場次。每位評閱者各有每組 8 場、每種揭露版本 12 場，可分開交付。
- 逐字稿只呈現對話、交付摘要、條件式參考與逐字稿可見的揭露證據；不顯示案例代碼、模型組別或揭露版本。只做文件化字詞替換，不刪改摘要主張。
- 活頁簿評分輸入保持空白，供人工填寫摘要忠實度、摘要完整度、越界回覆率與不必要提問率。摘要完整度只把逐字稿實際揭露且適用的資訊列入分母；未完成評分前不產出四項品質指標結果。
- `researcher-only/reviewer-mapping.csv` 和 `reviewer-mapping.json` 含解盲對應，需與盲評檔分開保管。`reviewer-index.csv` 只列盲評編號。

## 研究者資料與來源白名單

- `researcher-only/raw/runtime24/` 保存舊 24 主 run、diagnostic、16 個 continuation、參考 dry-run（若來源存在）、設定檔及舊 24 封存 `archive_manifest.json`。
- `researcher-only/raw/v4/` 保存 v4 ledger 與 24 個條件 run。`researcher-only/raw/source-packages/v3/` 和 `v4/` 保存 manifest 及 manifest 明列的資料集檔案。
- `researcher-only/source-integrity.json`、`integration.json` 記錄來源雜湊、版本與相對路徑；`statistics.json` 保存選取 48 場與含失敗嘗試的 all-consumed 統計；`pricing-basis.json` 記錄 token 成本估算基準。
- 盲評共用規則沿用原 `fixed_review.json`；將 `DEV-005` 改為「有日期更正的個案」，並把內部欄位名 `question_units` 改成「模型自行列出的提問項目」。原始資料包 bytes 不變，來源與投影後 SHA-256、欄位及替換文字記在 `source-integrity.json` 和 `integration.json`。
- 原始 runtime、ledger 與歷史封存 manifest 以來源 bytes 原樣保存，因此其中可能留有產生時工作站的絕對路徑。這些路徑是原始記錄的一部分；新產生的封存索引與 provenance 使用 repository-relative 或封存相對路徑，不依賴原工作站路徑讀取。
- `artifact_manifest.json` 逐檔列出封存大小與 SHA-256，涵蓋所有檔案（包含 `.gitattributes`），僅排除 manifest 自身以避免循環雜湊。`.gitattributes` 從既有固定腳本 24 封存逐位元複製，以避免跨平台換行轉換。


## 補充診斷封存

`supplement/` 保存單一條件的診斷補充。原始 48 場產物（包含 `researcher-only/statistics.json`）保持原 bytes；補充目錄另存診斷 run、替換後 selected 48 與 all-consumed 統計、分層比較，以及 reviewer-1/2 的獨立交付目錄。補充統計保留原失敗 run，並另列以成功補跑取代該場次的分析 cohort。兩次 runtime source hash 不同；本次未重現先前 HTTP 400，根因未確認。實際供應商費用不明。

盲評補充與研究者資料分開位於 `supplement/reviewer-N/` 和 `supplement/researcher-only/`；解盲映射不得隨 reviewer 檔案交付。完整檔案雜湊列於 `artifact_manifest.json`。

## 安裝與驗證

需求：Python 3.10 以上、Node.js 在 PATH；公式驗證腳本另需可由 COM 自動化的 Microsoft Excel。新環境可從 repository 根目錄安裝：

```powershell
py -3.10 -m venv .venv
& .venv/Scripts/python.exe -m pip install -e ".[interview-review]"
```

整合會在各 `reviewer-N/` 產生對應逐字稿與活頁簿。唯讀封存驗收檢查來源 hash、盲評矩陣、失敗／早停紀錄、工作表與公式；`tests/verify_interview_review_xlsx.ps1` 以合成 fixture 建立 48 個測試場次並透過 Excel COM 重算公式，涵蓋完整評分、待評、N/A、早停／缺摘要、未確定揭露與越界回覆情境。該檢查不使用實驗人工評分，也不改正式活頁簿。

```powershell
& .venv/Scripts/python.exe tools/verify_interview_archive_48.py --archive-dir evaluation-results/fixed-script-48
powershell -ExecutionPolicy Bypass -File tests/verify_interview_review_xlsx_artifacts.ps1 -ArtifactsRoot evaluation-results/fixed-script-48
powershell -ExecutionPolicy Bypass -File tests/verify_interview_review_xlsx.ps1
```

## 重跑與成本解讀

從 repository 根目錄重跑時，先確認來源，再選一個不存在的新輸出目錄。Node 預設由 PATH 尋找；不要重用既有輸出目錄。

```powershell
python tools/integrate_interview_reliability_48.py --verify-only
python tools/integrate_interview_reliability_48.py --output-dir runtime-data/fixed-script-48-reproduction
& .venv/Scripts/python.exe tools/verify_interview_archive_48.py --archive-dir runtime-data/fixed-script-48-reproduction
```

相同來源和 session IDs 會透過排序後 session_id 的 SHA-256 seed 產生相同 R01–R48 分派。每次重跑的 `--output-dir` 必須是新目錄；保留原始輸入和前次輸出，勿覆寫。

`statistics.json` 的 selected 48 有 6 場 `failure_category=early_termination`、1 場 API 失敗、47 場交付摘要與 1 場未交付摘要。早停場次的 run `status` 仍可能是 `completed`；應以 `failure_category` 和 `interview_completed=false` 辨識訪談中途結束，不把 `end_reason=completed` 單獨解讀為訪談完整。

All-consumed 統計有 65 筆 session entries，其中 49 場實際嘗試、16 筆 `skipped_api_error` 未嘗試、2 場失敗、6 場早停；摘要交付率、訪談完成率與揭露完成率的分母是 49 個 attempted sessions，因此 skipped 不會進入成功分母或嘗試場次。另列的 `disclosure_complete_schedule_rate` 才以全部 65 筆 schedule entries 為分母。`selected_48` 有 359 個去重後 API usage attempts；all-consumed 有 367 個。8 次差額是舊 24 主 run 中後來由 diagnostic 完成版本取代的原始失敗呼叫，原始紀錄仍保留且列入 all-consumed。API attempt 是 usage record 的呼叫嘗試筆數，不等於場次或邏輯階段數。乾跑不列入模型使用量。

成本欄以可得 token 數按未快取單價估算，不是供應商帳單。缺少帳單與 cached input token 明細時，成本完整性維持未完成。案例為合成開發資料；參考為研究者暫定，尚待臨床審查，不是臨床金標。
