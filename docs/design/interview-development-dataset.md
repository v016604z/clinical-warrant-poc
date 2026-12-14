# HIV 訪談開發資料匯入

`data/incoming/dev_hiv_interview_cases_v1/` 是來源副本的唯讀輸入位置。歷史 v1 package 由已移除的 importer 轉換而來；本文件保留該資料格式與隔離設計的沿革，不提供已失效的匯入入口。來源八案含集中／分散版本，分別映射為 `centralized`、`distributed`，並保留原 `variant_id` 與 `variant_type`。

歷史標準化包 `evaluation/interview/development/dev_hiv_interview_v1/` 已不在工作樹；其來源副本仍位於 `data/incoming/dev_hiv_interview_cases_v1/`。目前保留的八案包是 `evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases/`，使用 fixed-script v4 並有不同版本來源，不可當作 v1 package 的 byte-identical 替代品。現行 package 內每案有獨立 profile、script、reference JSON；profile/reference 的 `source_private` 保存來源原始物件，模擬回答全文與來源 event ID 留在 script。受測模型只應收到 task、knowledge、初始 metadata、開場，以及模擬對話中實際揭露的回覆。reference 與 profile 不可放入模型上下文。

來源 `not_defined` facts 不進入模擬 facts；原始資料仍由私有 profile 保存。`superseded` fact 轉成當時已知的 `known` 值，另以 `source_status: superseded` 保留原狀態；更正事件原樣保留 `supersedes` 關係。`unknown`、`declined`、`not_applicable`、`not_obtained`、`unresolved` 狀態不互相轉換。性別由 `initial_metadata.self_gender` 公開，並透過 `metadata_fact_map` 記錄來源 fact ID，不當成 opening 揭露。

匯入器會檢查來源數量、唯一 ID、版本配對、fact 參照、揭露可達性與 question registry 對應。`provenance.json` 記錄來源六個檔案的原始路徑與 bytes SHA-256；沒有把這六個檔案另行複製進標準包。匯入輸出採新目錄排他建立，已存在時拒絕覆寫。所有標準化 JSON 使用 UTF-8、LF 與 manifest SHA-256。預設 `time_anchor` 取來源建立日期的台北午夜，只供工程執行時使用，不推算個案時間。

`knowledge_bundle.json` 不含醫療規則或來源，狀態為 `awaiting_reviewed_sources`。review reference 是研究者暫訂檢查方向，並非醫療金標或衛教來源。來源個案全屬開發資料，不得用作獨立效果評估集。
