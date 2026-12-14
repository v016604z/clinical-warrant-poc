# 訪談開發資料來源與隔離

`data/incoming/dev_hiv_interview_cases_v1/` 是原始來源副本，僅供研究溯源，不直接作為 runner 輸入。舊版標準化資料包及其產製入口已移除；不可依歷史文件重建或替換該資料包。

目前保留的 v2 CDC package 位於 `evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212/`。v4 fixed-script package 的 manifest 鎖定 v2 manifest SHA-256 作為主要來源，並鎖定 v3 fixed-script manifest，記錄沿用的舊案來源。v4 的 DEV-003、DEV-005、DEV-006、DEV-007 資料檔逐位元沿用 v3；其餘新案使用 v2 來源。相關來源檔與 hash 保存在 v4 manifest 和 48 場研究封存內。v4 不是已移除標準化資料包的逐位元替代品。

受測模型只取得公開 task policy、knowledge bundle、初始公開 metadata，以及對話中實際揭露的訊息。profile、reference、隱藏事實、未揭露答案與模擬器 ledger 不進入模型上下文。原始 profile 與 reference 保留於資料包私有欄位，僅供模擬、來源檢查及研究者評閱。

資料狀態不可互換：`known`、`unknown`、`declined`、`not_applicable`、`not_obtained` 與 `unresolved` 各自表示不同證據狀態。明確更正保留被取代事實與來源關係。初始 metadata 不等於對話揭露；評閱只能依當時可見訊息及公開 metadata 判讀。

本文件描述來源沿革與資料隔離，不提供舊版資料包匯入命令。v4 固定腳本設計及已封存研究結果見[48 場研究指南](../guides/interview-fixed-script-48.md)，一般資料包離線執行見[實驗工具指南](../guides/interview-experiments.md)。
