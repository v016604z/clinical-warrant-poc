# 封存資料

此目錄保留研究資料快照與來源文件；封存資料不會自動載入目前 runtime。

- `datasets/`：外部研究資料集與原始 CDC QA 快照。
- `taxonomy/`：CDC FAQ 分類定義、來源對照與其說明。

此 checkout 包含 `datasets/tw_cdc_hiv_qa/snapshot-20261209/` CDC QA 快照與 manifest，另保留較早的歷史快照。訪談使用版本鎖定的 Knowledge Bundle 與 `evaluation/interview/` 資料包；不會直接從本目錄載入原始快照。新增快照或來源資料時，請依 [`docs/guides/data-collection.md`](../../docs/guides/data-collection.md) 蒐集並記錄來源與使用權利。
