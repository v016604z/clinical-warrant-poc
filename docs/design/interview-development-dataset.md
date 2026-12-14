# HIV 訪談開發來源格式與隔離設計

`data/incoming/dev_hiv_interview_cases_v1/` 是原始來源副本的唯讀位置。舊版標準化 package 的產製流程已移除；本文件保留原始資料格式與隔離設計，不提供現行匯入入口。原始八案含集中／分散版本，分別映射為 `centralized`、`distributed`，並保留原 `variant_id` 與 `variant_type`。

原始來源的六個檔案與 SHA-256 保存在 v2 CDC package 的 `provenance.json`。目前保留的八案 package 是 `evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases/`；其 manifest 將 CDC package `evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212` 記為 `source_dataset`，並鎖定該來源 manifest SHA-256；另將 v3 fixed-script 資料記為舊四案的 `legacy_source_dataset`，相關來源檔保存在[48 場封存的 v3 source package](../../evaluation-results/fixed-script-48/researcher-only/raw/source-packages/v3/)。因此 v4 是以 v2 CDC package 為基礎並保留 v3 舊案來源的 fixed-script package，不是舊標準化 package 的逐位元替代品。v4 package 每案有獨立 profile、script、reference JSON；profile/reference 的 `source_private` 保存來源原始物件，模擬回答全文與來源 event ID 留在 script。受測模型只應收到 task、knowledge、初始 metadata、開場，以及模擬對話中實際揭露的回覆。reference 與 profile 不可放入模型上下文。

來源 `not_defined` facts 不進入模擬 facts；原始資料仍由私有 profile 保存。`superseded` fact 轉成當時已知的 `known` 值，另以 `source_status: superseded` 保留原狀態；更正事件原樣保留 `supersedes` 關係。`unknown`、`declined`、`not_applicable`、`not_obtained`、`unresolved` 狀態不互相轉換。性別由 `initial_metadata.self_gender` 公開，並透過 `metadata_fact_map` 記錄來源 fact ID，不當成 opening 揭露。

舊版 package 的產製流程曾檢查來源數量、唯一 ID、版本配對、fact 參照、揭露可達性與 question registry 對應。其 `provenance.json` 記錄來源六個檔案的原始路徑與 bytes SHA-256，未把來源檔另行複製進標準包；產出時要求新目錄，標準化 JSON 使用 UTF-8、LF 與 manifest SHA-256。預設 `time_anchor` 取來源建立日期的台北午夜，只供工程執行時使用，不推算個案時間。這些是歷史格式與隔離規則，不是可用命令或現行 importer 規格。

`knowledge_bundle.json` 不含醫療規則或來源，狀態為 `awaiting_reviewed_sources`。review reference 是研究者暫訂檢查方向，並非醫療金標或衛教來源。來源個案全屬開發資料，不得用作獨立效果評估集。
