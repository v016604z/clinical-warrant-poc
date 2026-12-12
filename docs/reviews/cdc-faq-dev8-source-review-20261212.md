# CDC HIV FAQ DEV-8 來源審核紀錄

本紀錄整理 FAQ-02、FAQ-08、FAQ-09、FAQ-10 的原文比對、現行官方內容交叉核對、用途範圍與重用權利證據。審核者記為 `Codex automated source review`；這是來源與資料用途審核，不代表臨床專家核准，也不提供個人化診斷、暴露判定、篩檢時點或治療建議。

機器可讀的逐來源證據及 12 筆來源 dispositions 見 [cdc-faq-dev8-source-evidence-20261212.json](cdc-faq-dev8-source-evidence-20261212.json)。JSON 記錄於 2026-12-11 17:59:26 UTC 建立；在任何 review record 引用其 SHA-256 後，應視為不可變證據版本。若發現需修正，請建立新版本及新輸出，不要靜默改寫。

## 審核結論

以下 4 筆來源可作本實驗 Bundle 的一般衛教候選。每筆都逐字比對 2026-12-09 CDC 快照與官方 FAQ 目前顯示的相同段落，分開記錄來源頁內更新日期與查核時間；也檢查了回答區塊的附件、媒體、連結、第三方標示與限制。這個一般教育用途不會讓任何內容成為臨床規則，也不表示它適用於 DEV-001 的未知物質情境。

| FAQ | Source ID | 範圍 | 審核限制 |
|---|---|---|---|
| FAQ-02 | `tw_cdc_hiv_qa:d97fd885ff730045f8503db2043b52812bbfba7a5116221f437bbbe74aa8ad76` | 一般傳播途徑概念 | 不判斷個人暴露事件、感染機率、是否需檢驗或治療。 |
| FAQ-08 | `tw_cdc_hiv_qa:e96f804dcf92476acd4f36534dd1bd6e32e3e03ccbd681c33b72c7d4668cee49` | 全程正確使用保險套可降低性病風險 | 不宣稱可防止所有性病；原文口訣不視為完整、現行的操作教學。 |
| FAQ-09 | `tw_cdc_hiv_qa:b22acb62e803950723d56d4aa8b3105abbe31f50753a66c088fe8972429aa0aa` | 一般日常共處（含題目所問共用馬桶與洗衣設備） | 不涵蓋可見血液/體液暴露或其他個人事件判讀。 |
| FAQ-10 | `tw_cdc_hiv_qa:76f858054012e21104c75e82264da5757947b329ad70a828782eca92790c884a` | 聊天、空氣與唾液不是 HIV 傳播途徑 | 不把「聊天不傳染」外推到血液或其他體液接觸。 |

官方交叉來源：WHO《HIV and AIDS》Fact Sheet，2026-07-27，Transmission 段落，說明一般日常接觸不會感染 HIV；Taiwan CDC「疾病介紹」的「傳染方式」段落列出三大傳播途徑（查核時未顯示頁級更新日期）；U.S. CDC《How HIV Spreads》更新於 2024-11-25，說明傳播相關體液須接觸黏膜/受損組織或進入血液，且唾液不會傳播；Taiwan CDC「性傳染病衛教」相關 Q&A 更新於 2025-06-23，說明保險套有效但非百分之百保護，部分皮膚/黏膜病灶可能透過接觸傳播。官方 URL、段落位置、日期與摘要均在 JSON evidence record。

Rights 是獨立檢核。CDC 政府網站資料開放宣告第 1 節授權 CDC 自有著作權網站材料的重用；第 2 節列第三方與例外材料，第 3–5 節列署名及不暗示背書要求。四個答案區塊均為純文字；原始 HTML 的答案容器沒有附件、圖片、超連結、影音或第三方/特別聲明標示。重用時須保留各 FAQ 原始 CDC URL 署名，不得暗示疾管署背書。rights 檢核沒有推導任何醫療結論。

## 其餘來源狀態

12 筆來源都列在 JSON evidence record。未完成實質逐來源核對者不標成通過：

- FAQ-01 在 DEV-001/FAQ-01 配對維持「本案不採用」；此配對判斷不是來源全域否決。
- FAQ-03、FAQ-04 的空窗期、檢驗方法與陰性結果解讀屬時效/個案敏感內容，暫列 conditional、待後續審核。
- FAQ-05 的篩檢頻率建議及 FAQ-06 的篩檢服務資訊未完成來源核對，暫不發布；FAQ-06 的名單與連結尤其需要當前服務頁核查。
- FAQ-07 含行為別相對風險排序及條件，先列 conditional，不進 runtime Bundle。
- EX-01、EX-02 維持排除候選：前者不能回答 DEV-007 的藥物交互作用，後者不能判定個人是否需要 PEP。

這些狀態不是通過或醫療否決；後續要發布需另有來源證據、用途、時效、rights 和 scope 檢核。

## 發布與新資料包紀錄

原始 CDC snapshot 為 2026-12-09；來源審核與 Bundle 發布為 2026-12-12。Bundle 保留 FAQ 各自原始更新日期，並非重新發布 CDC 原文。發布候選輸入含 **119 個來源**，僅 4 個完成此用途審核並進入 runtime Bundle；其餘 115 個來源留在稽核輸入中，不代表已審核或核准。Bundle 有 **4 sources、0 rules**。新版 dataset 為 `2.0.0`；沒有改寫 v1。

- 版控稽核包：[README](cdc-faq-dev8-release-20261212/README.md)、[release_manifest.json](cdc-faq-dev8-release-20261212/release_manifest.json)、[publisher provenance](cdc-faq-dev8-release-20261212/provenance_manifest.json)。Release manifest SHA-256 `1e4f43e18d23a25cc02a21c802cdfa034fd2a22654b2d81821847c65ebc796b6`；其中保存 119-source candidate、KB run、輸出檔與來源 snapshot 的 hashes。
- Published Bundle：[knowledge_bundle.json](cdc-faq-dev8-release-20261212/knowledge_bundle.json)；version `snapshot-20261209+approved.aceb788cc359d9fa`；檔案 bytes SHA-256 `97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba`；publisher canonical JSON SHA-256 `f0073fa560a233980bde97c309b332633b0eca92f39f14c9a4a285d2a575adb7`（sorted keys, compact separators）。前者是 UTF-8 檔案 bytes digest，後者是 canonical content digest；release manifest 和 publisher provenance 均分欄記錄兩者。Bundle 有 4 sources、0 rules。
- Bundle outputs：[review_records.jsonl](cdc-faq-dev8-release-20261212/review_records.jsonl)（SHA-256 `ea0d178a4e4310dc3983f101df6513e614abad33753add10ce7c463e2e9266a2`）、[coverage_report.json](cdc-faq-dev8-release-20261212/coverage_report.json)（SHA-256 `f58cca4f9e05a1a282a547db7883ec550c958f924a519b23c1963fbd0432ba18`）、reviewed input [review_queue.reviewed.jsonl](cdc-faq-dev8-release-20261212/review_queue.reviewed.jsonl)。Audit package 同時保留完整 candidate 119-source 與 KB run inputs；這些 copies 供追溯/replay，不是 runtime sources。
- Runtime sources：FAQ-02 `d97fd885ff730045f8503db2043b52812bbfba7a5116221f437bbbe74aa8ad76`、FAQ-08 `e96f804dcf92476acd4f36534dd1bd6e32e3e03ccbd681c33b72c7d4668cee49`、FAQ-09 `b22acb62e803950723d56d4aa8b3105abbe31f50753a66c088fe8972429aa0aa`、FAQ-10 `76f858054012e21104c75e82264da5757947b329ad70a828782eca92790c884a`。
- v2 dataset：[dev_hiv_interview_v2_cdc_general_education_20261212](../../evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212/)；Manifest version `2.0.0`；manifest SHA-256 `f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa`。Manifest 鎖定 Bundle 檔案 bytes SHA-256 `97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba`；來源 v1 dataset Manifest SHA-256 `50d2b9872e3a7657bcb2edf12a14d5158783b1dd665f38ecaa14752e638ac09e`。

### 驗證紀錄

- Dataset 載入驗證：成功，version `2.0.0`、4 approved sources、`rules=[]`。鎖定命令與驗證依據列於 [release audit README](cdc-faq-dev8-release-20261212/README.md) 與 [release manifest](cdc-faq-dev8-release-20261212/release_manifest.json)。
- Offline publisher replay：再建的 Bundle、coverage report、review records 均與 audit core byte-identical；hash 對照列於 release manifest。這驗證可重現發布產物，不是內容的臨床有效性驗證。
- 聚焦 pytest：`pytest tests/interview_evaluation/test_development_simulator.py tests/interview_evaluation/test_bundle_lock.py tests/interview_evaluation/test_development_runner.py -q`，工程回報 **28 passed、0 skipped**；5 個 v2 測試均已執行。
- Fake-agent smoke：工程回報 **48/48 sessions completed、0 failed、480 logical calls、0 model calls、90 needs-manual-review sessions**。工程對 smoke private ledger 作唯讀分布分析：90/90 標記皆為 `compound_question_unresolved`，分布為 DEV-001 42、DEV-002 24、DEV-004 15、DEV-005 9；這是 Fake agent 對多目標複合問句採用的保守 fallback，標記本身不代表 90 筆臨床異常、答案錯誤或 LLM 品質。該批記錄無 `event_ref` / quote-refusal 標記。此次 run 中，DEV-002 的揭露事件鏈仍記錄到 D2-E1；DEV-006 兩種腳本合計 0 筆 manual-review 標記，並記錄 D6-E2 及相關事件意圖揭露。這些是該次 Fake-agent smoke 的工程觀察，沒有同條件 v1 baseline，故不推論整體改善比例。此 smoke 不是 LLM 或臨床品質評估；沒有付費 API/model call。runtime JSON 僅本機輔助產物，不作版控稽核依據。
- `git diff --check`：通過，exit code 0；無 whitespace errors。
- Reviewer 為 `Codex automated source review`。Bundle 發布、dataset load 與工程測試不等同臨床內容核准或臨床效力證明。
- 此來源 evidence JSON SHA-256：`a7db84979e60da047742a18e3005859c5d9fc13c56485b1cae3364ca9634d3b9`。該 JSON 已被發布記錄引用，保持不變；發布和驗收記錄只更新於本 Markdown 或另建文件。
