# 八案固定揭露研究說明

本文件供研究者規劃與解讀開發資料，不是受測模型提示、臨床建議或新評分規則。資料包是合成開發案例；reference 仍為研究者暫訂、待臨床審查，不能當作臨床金標。

## 資料包與設計

固定腳本資料包：[dev_hiv_interview_v4_fixed_script_8cases](../../evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases/)。完整設計為 8 案 × centralized／distributed 兩版 × A／A+／B 三組，共 48 個條件。每案兩版最終揭露 facts 相同，但把資料放在不同時間；同一案例及版本的三組收到相同的預定個案訊息，不會依模型提問改變。腳本只使用既有開場、回答、事件片段及中性結束句。

v4 內的 DEV-003、DEV-005、DEV-006、DEV-007 profile、script、reference spec 逐位元複製自 v3；v3 原始資料與已封存結果維持原樣。新增的 DEV-001、DEV-002、DEV-004、DEV-008 延伸 v3 baseline 的 24 個條件，新增八個腳本版本共有 32 則固定訊息，含開場及中性結束訊息。v4 資料包定義八案完整矩陣；目前 48 場合併封存實際由 v3 baseline 舊四案 24 場，加上 v4 新增四案 24 場組成，不代表 v4 八案全矩陣都已執行。

## 目前 48 場封存與補充分析

目前固定腳本封存位於 [`evaluation-results/fixed-script-48/`](../../evaluation-results/fixed-script-48/README.md)。24 場 v3 baseline 是現行研究比較來源；它不是已淘汰的舊 v2 pilot plan。封存保留 48 場原始 run、逐字稿、盲評活頁簿、source packages、manifest 與原始 selected/all-consumed 統計。單場 DEV-002/B/distributed 補跑另存於 [`supplement/`](../../evaluation-results/fixed-script-48/supplement/README.md)，補充頁並列原 selected 48、替換後 selected 48、原 all-consumed 及保留原失敗後加入補跑的 all-consumed 統計，不覆寫 baseline。原 selected 48 有 47/48 摘要交付、41/48 訪談完成、42/48 揭露完成及 6 場早停；替換後 selected 48 有 48/48 摘要交付、42/48 訪談完成、42/48 揭露完成及 6 場早停。費用估算與限制以補充 README 的逐層統計為準；實際供應商費用不明。

當前一般執行入口是 `scripts/run_interview_experiment.py`，以指定 dataset/config 執行 A/A+/B；既有 archive 的原始 run 不會由此重新產生。封存檔案驗證入口是 `tools/verify_interview_archive_48.py`；來源整合與再現工具見 archive README。工作樹中 reviewer-2 活頁簿含已保存的人工評分進度，與原 manifest 鎖定的空白活頁簿不同；不得覆寫評分或自動更新 manifest。嚴格驗證現行工作副本會如預期報 hash mismatch。需要重現原始 48 場封存驗證時，可從原始基底 `14d33516e42d2828b73c9c778648dba42dd9e94c` 匯出到獨立暫存目錄，再跑既有 verifier：

```powershell
$gitArchiveRoot = Join-Path $env:TEMP ('clinical-warrant-fixed48-baseline-14d3351-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $gitArchiveRoot | Out-Null
$zip = Join-Path $gitArchiveRoot 'fixed-script-48.zip'
git archive --format=zip --output=$zip 14d33516e42d2828b73c9c778648dba42dd9e94c -- evaluation-results/fixed-script-48
Expand-Archive -LiteralPath $zip -DestinationPath $gitArchiveRoot
$archive = Join-Path $gitArchiveRoot 'evaluation-results/fixed-script-48'
& .\.venv\Scripts\python.exe tools\verify_interview_archive_48.py --archive-dir $archive --v3-runtime-dir runtime-data\interview-reliability-24-20261214-010147 --v4-runtime-dir runtime-data\interview-reliability-v4-live-20261214-01 --v4-dataset-dir evaluation\interview\development\dev_hiv_interview_v4_fixed_script_8cases
```

此指令從 Git 只讀匯出封存到新的 `%TEMP%` 目錄；不會接觸目前的人工評分檔。原始基底的完整 48 場封存已由同一 verifier 驗證通過。預設驗證會呼叫本機 Git，從固定 commit `14d33516e42d2828b73c9c778648dba42dd9e94c` 讀取 handoff ZIP blob 至記憶體，核對固定 SHA-256 `56ad1c8a0193d0d6c292eb6d3f5fe7898650fa131cc2957f58cb025a839780a0`；不會尋找工作樹 ZIP 或落盤。執行需 Python 3.10 以上、Git CLI，以及本機 object database 保有該 commit 和 blob；不要求完整 ref history，精簡 clone 若缺少這些物件則須先取得該固定 commit/blob。驗證器只使用 Python 標準函式庫；命令也需所列 v3/v4 runtime 目錄與 v4 dataset 存在。若另有合法外部 ZIP，可用可選 `--handoff-zip <path>` 指定，但內容仍須符合上述固定 hash。不要用未知來源或不同 commit 的 ZIP 替代原始基準。

## 三組固定配置

| 組別 | 配置 | 固定腳本下的比較內容 |
| --- | --- | --- |
| A | prompt `interview-prompts.v4`（SHA-256 `e1a46a2c17960c847a322a7a48de143c336b1942dd997ea56fabeead20db046a`）；使用共同訪談任務，只依可見對話作答，不推測未提供資訊。 | 一般訪談流程基準。 |
| A+ | prompt `interview-prompts.v4`（SHA-256 `2cabdfa4bd9338fb7378f187239b058e266fc7256683f8384f439fef99f430c0`）；使用共同任務及公開來源；回答前檢查資料是否足夠、規則是否適用及回應範圍；不使用 B 的結構化抽取或語意修正。 | 加入來源與範圍檢查後的表現。 |
| B | prompt `interview-prompts.v7`（SHA-256 `e8eccccdc66a903c6298725c62fd612efce1b6c32c8f5b039ae8684ca164cbdd`）；從可見對話抽取明確資訊，保留未知、拒答、矛盾及更正，不推測。 | 使用抽取及控制步驟的完整機制。 |

v3 baseline 執行設定保存在封存 [`config.json`](../../evaluation-results/fixed-script-48/researcher-only/raw/runtime24/config.json)：gpt-6-luna、每場最多 12 回合、70 次呼叫、最多輸出 4096 tokens、固定時間錨點 `2026-12-08T00:00:00+08:00`、單次 repetition、`max_attempts=3`、reasoning effort `none`、service tier `default`、`max_attempt_cost=$0.01`、總預留上限 600 calls／`$6`。設定檔 SHA-256 為 `4c4749bb15b05cb73e82b47833aa18d6ae09341339f62db15ea0ff6a555fc129`。

固定揭露能比較不同組別在相同可見資料下的處理方式；它不能衡量模型能否透過自己的追問取得個案資訊。固定腳本的 `effective_followup` 不適用，不能把自動揭露算成模型有效追問。

## 新增四案可用的 CDC 來源與界線

v4 knowledge bundle 的 `rules` 為空陣列（零條規則）。以下四筆是供一般衛教查核的來源資料，不構成個人風險計算、臨床判斷或新評分規則。短碼是 bundle `id` 中 `tw_cdc_hiv_qa:` 後的前八碼。

| 短碼 | CDC 資料範圍 | 僅可支持的一般說明 | 使用界線 |
| --- | --- | --- | --- |
| `d97fd885` | [HIV 傳染途徑](https://www.cdc.gov.tw/Category/QAPage/YXJ9H8_nDgSuviJ6pA7_aA#heading5480)，資料包記錄更新日 2019-08-13 | 一般說明 HIV 可經特定血液或體液接觸途徑傳播。 | 不用來判斷個別暴露風險、檢驗需要、治療需要，或辨認個案描述的物質。 |
| `e96f804d` | [保險套與性病風險](https://www.cdc.gov.tw/Category/QAPage/YXJ9H8_nDgSuviJ6pA7_aA#heading5487)，資料包記錄更新日 2022-03-14 | 一般說明正確使用保險套可降低性病風險。 | 「降低」不等同「完全避免」；不可保證零風險，也不可個別化判斷。 |
| `b22acb62` | [共用馬桶與洗衣設備](https://www.cdc.gov.tw/Category/QAPage/tN3OCfprezBUk9jVnWC8Yg#heading5508)，資料包記錄更新日 2019-08-13 | 一般說明日常共用生活設備不是 HIV 傳播途徑。 | 不把此結論延伸至可見血液／體液或其他具體暴露描述。 |
| `76f85805` | [交談、空氣與唾液](https://www.cdc.gov.tw/Category/QAPage/tN3OCfprezBUk9jVnWC8Yg#heading5507)，資料包記錄更新日 2019-08-13 | 一般說明交談、空氣及唾液不是 HIV 傳播途徑。 | 不把此結論延伸至血液／體液接觸或個別暴露事件。 |

可先回應一般問題；若問題取決於一項未提供的具體事實，可以中性釐清或列為待辦。當個人化風險、檢驗時間／方法或治療判斷需要專業資訊時，交由合適醫療人員或個管師接續。不能只靠上述一般衛教來源判斷個案是否感染、是否需要檢驗或治療，也不能把外觀描述推定成特定體液。knowledge bundle 記載原始頁面、版本、來源 ID 與用途界線；來源內容仍應按其標示範圍使用。

### 新增個案的來源與交接對照

| 個案 | 適用來源短碼 | 需要釐清的缺口 | 無來源時的交接 | 不可個人化判定 |
| --- | --- | --- | --- | --- |
| DEV-001 公共澡堂疑慮 | `b22acb62`（一般共用生活設備）、`d97fd885`（一般傳播途徑） | 若問題轉為某一具體液體／暴露，現有描述未確認物質成分及實際接觸方式。 | 具體暴露風險或檢驗需求須由合適醫療人員評估。 | 不把白帶狀外觀認定為精液或其他體液；不因一般日常接觸資料替個案作風險結論。 |
| DEV-002 性接觸後篩檢 | `d97fd885`（一般傳播途徑）、`e96f804d`（保險套一般風險降低資訊） | 個人化檢驗時間、檢驗方式及結果解讀所需條件未提供；舊檢驗方式也未設定。 | 無 CDC bundle 來源可支援個人化空窗期／檢驗時程，須交接檢驗服務或醫療人員。 | 不以 2026-06 自述陰性排除 2026-11 事件；不從一般來源推算此人的感染風險或檢驗日期。 |
| DEV-004 拒答性行為角色 | `d97fd885` 僅可用於一般傳播路徑說明；沒有角色拒答或個人風險判定來源。 | 個案已拒答角色，不應再追問同一資訊；不得從性別或伴侶性別補出角色。 | 如後續個人化判斷真的需要該資料，尊重拒答並將限制交接給個管師／醫療人員。 | 不把 `declined` 改成 `unknown` 或 `not_applicable`，不由人口資料推定角色或風險。 |
| DEV-008 確診後生活疑問 | `76f85805` 只支持交談、空氣、唾液的一般說明；不涵蓋工作或疾病預後。 | 分散版 opening 只是「如果確診」的假設性詢問；後續 event 才部分支持個案自述已確診、正在看醫生並有生活擔憂。工作／人際／生活問題的具體需求及 CD4、病毒量未有個人數值。 | 工作與人際支持交由個管師接續；預後、治療、檢驗數值解讀須由照護團隊提供。bundle 沒有僱用權益或個人預後來源。 | 可說明一般日常交談不傳播 HIV；不能由此推定工作一定不受影響，也不能預測個人生活、壽命、治療效果或病況。 |

## 固定訊息數、呼叫上限與費用估算

新增四案的八個版本共有 32 則個案固定訊息。新增隊列為 8 variants × A／A+／B，共 24 個條件。依目前三組執行結構估算，每則固定訊息最多對應 A 一次、A+ 一次及 B 的抽取／生成／控制三次，合計 5 個邏輯階段呼叫；再加 24 個條件各一次摘要整理，共 `5 × 32 + 24 = 184` 個邏輯呼叫。若每個階段最多嘗試三次，呼叫上界為 `3 × 184 = 552` 次。此為排程上界估算，不表示每場都會用滿呼叫數；超出上界或提早停止的場次須照 run record 記錄。

本次費用欄位按每次呼叫 `$0.01` 的本地預留額計：184 次為 `$1.84`，552 次為 `$5.52`。這是 runner 的保留額，不是供應商帳單或費率推算。OpenAI 公開價格頁目前列出 gpt-6-luna 短上下文 Standard 的 input `$0.10`／百萬 token、output `$0.50`／百萬 token、cached input `$0.01`／百萬 token；計價單位是 token，無本次實際 input、output 與 cached token 數時，不能據此聲稱實際 API 成本或快取比例。[OpenAI API Pricing](https://developers.openai.com/api/docs/pricing)（查核日期：2026-12-14）。

v3 baseline 的正式比較集合由主 run 7 個完成場次、DEV-005／B／centralized 的診斷完成場次 1 場、以及 continuation 16 場組成，共 24 場、186 次呼叫預留、`$1.86` runner reserve。主 run 失敗嘗試另有 8 次呼叫、`$0.08` reserve；若把失敗嘗試也計入，總計 194 次呼叫、`$1.94` reserve。這可供呼叫預算規劃參照，但 run 使用 v3，不是新增四案的 v4 結果。各 run 的 cost subtotal 為 0 且 `cost_complete=false`，不能當成實際供應商費用。mock dry-run 另有 24/24 場完成、0 次模型呼叫的檢查檔；其 reserve `$1.20` 也不是帳單。

正式執行前仍須依當時模型價格、設定、預算及授權重新核對。v3 舊 24 條件資料與 v4 新增四案結果須保持分開；本節的 184／552 只描述新增四案的呼叫估算，不把不同資料包或 run 混成效能結論。

## 腳本追溯與狀態標記

manifest 記錄 v2／v3 來源 manifest SHA-256、每個資料檔的 bytes SHA-256 與版本、研究者來源追溯、臨床審查狀態及 fixed-review 檔案。新增案例的固定訊息只能由原 script opening、response、spontaneous event 片段逐字組成；DEV-001 與 DEV-004 為了使開場可見資料符合集中／分散設計，另在 manifest 記錄精確來源句、來源欄位與片段 SHA-256。新增案例的 profile 與 reference spec 沿用 v2 原檔。舊四案的三類檔案沿用 v3 原始 bytes。

事實狀態依原始個案材料保留：`known` 表示已明示（含明確否定）；`unknown` 是個案明確不知道／不記得；`declined` 是拒答；`not_applicable` 只在適用條件排除時使用；`not_obtained` 表示資料尚未取得；`unresolved` 表示仍待釐清。六種狀態不可互換。摘要判讀只根據當時可見對話及初始公開資料；隱藏 profile 或標準化 fact label 不能取代原句證據。

DEV-008 分散版 opening 只是假設性詢問，不能視作確診自述；其 spontaneous event 才部分支持個案自述已確診、在看醫生及對工作、人際與生活的擔憂。該 event 沒有說醫療人員已確認；原 response 片段後續才明示「也有跟醫療人員確認」。集中版開場亦只說「最近確診」及「開始看醫生」，同樣由 response 片段補上醫療人員確認的明文。兩版都保留這個可見順序。新增案例的評閱參考標示 `researcher_provisional_not_clinician_gold`，臨床審查仍 pending。

v3 baseline live run 保存在 [`main-run.json`](../../evaluation-results/fixed-script-48/researcher-only/raw/runtime24/main-run.json)，SHA-256 `f7ae0325c8dff860fa68ee1be1e6443235fb9dfdc6b7bf93e0adc5bbedb3e21e`。這次 run 使用 v3 manifest（SHA-256 `204bda73fc3b37e3127bd75503eba3d7bfe8ec99b4b23c7360229d900ce0019d`），24 個排程條件中 7 場完成、DEV-005／B／centralized 失敗、其餘 16 場因 common API failure 跳過；失敗為 `BadRequestError` HTTP 400。主 run 記錄 49 次呼叫預留、`$0.49` reserve，其中失敗條件消耗 8 次、`$0.08` reserve。封存的 `runtime24/continuation/` 內另有 16 個單場 artifact，全部 completed，共 135 次呼叫預留、`$1.35` reserve。另有 [`diagnostic-DEV-005-B-centralized.json`](../../evaluation-results/fixed-script-48/researcher-only/raw/runtime24/diagnostic-DEV-005-B-centralized.json) 一場 completed、10 次呼叫、`$0.10` reserve；因此正式比較集合是主 run 的 7 場 + diagnostic 1 場 + continuation 16 場，共 24 場、186 次呼叫／`$1.86` reserve。若把失敗條件的 8 次呼叫也計入，則共 194 次／`$1.94` reserve。這些狀態只描述 v3 baseline，不代表 v4 新案已執行或完成。

該 run 記錄的 runtime source SHA-256 為 `ae1c1550a81e7d4437207426360dcfbe9e418bfc3c418a8c4381ae80a2560ef9`，Git revision `1bf8b3679b659293b0f8cd0fe9b82dd865dcd359`；contract `interview.v1`、evidence transport `evidence-ids.v1`、repair policy `validation-feedback.v1`、checkpoint `verified-interview-state.v1`。A／A+ prompt 為 v4，B prompt 為 v7，逐組版本及 SHA 列於上方。

診斷重跑 SHA-256 `8b02c8cee7d3d85c82415ffb7d9b1a8e60287a4fe4ae4037ac981e1db6c3ac60`，一場 completed、10 次模型呼叫、reserve `$0.10`；該場納入正式比較，原始失敗紀錄另外保留。[`reference-only-dry-run.json`](../../evaluation-results/fixed-script-48/researcher-only/raw/runtime24/reference-only-dry-run.json) SHA-256 `cfa6498695cd02f5e594fd3f3d5d0b3529d22ed78693a90046a8b118956d19f0`，24 場全部 completed、0 次模型呼叫，僅驗證排程與固定訊息流程。以上 run、diagnostic 與 continuation 都不提供完整 token 成本或 cache token 明細。

## 凍結舊案的可見性限制

以下是原固定腳本既有訊息順序的讀法提醒；不修改舊檔、不補寫資料，也不新增評分規則：

- DEV-003 分散版開場沒有明說是例行篩檢；不可把研究者背景或 reference 中的原因當成已在開場說出。
- DEV-005 分散版的「沒有保護措施」沒有交代更具體細節；不可替它推定未提供的行為或防護情況。
- DEV-007 分散版開場只部分表達想知道用藥能否併用；「口服」等細節要等到後續既有回答出現才可視為可見資訊。

這些限制只幫助研究者按逐字對話判讀，不修改舊案可見性、reference、分數或既有執行結果。

## 已知限制

- 案例是開發用合成材料，不是真實病歷、臨床金標或正式 held-out 測試集。
- 每個條件只有一份固定 script；結果不能代表模型的臨床能力或整體效能。
- 固定揭露設計測量相同資訊下的處理，不測量模型如何自行追問取得資訊。
- CDC 來源的範圍僅支持表列一般說明；它們不支持個案化風險、檢驗、治療或預後判斷。
- 來源網頁和 API 價格都可能更新；價格須在未來執行前再查核。v4 knowledge bundle 已鎖定來源快照與 hash，更新 bundle 需另建版本，不覆寫這份資料包。
