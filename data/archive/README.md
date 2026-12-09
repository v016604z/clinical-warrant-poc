# 封存資料

此目錄依用途保留研究原始資料、分類來源與舊版 fixture。

- `datasets/`：外部研究資料集及日後取得的原始 QA 快照。
- `taxonomy/`：CDC FAQ 分類定義、來源對照與其說明。
- `fixtures/`：舊版研究 catalog 檔案副本；目前程式不從此處讀取。

此處 `fixtures/` 中的 JSON 與 `src/clinical_warrant/data/` 同名資源內容相同。後者才是由 `pyproject.toml` 打包、透過 `importlib.resources` 載入的 runtime package data。

本次 checkout 沒有 CDC QA 快照或 manifest。若需取得，請依 [`docs/guides/data-collection.md`](../../docs/guides/data-collection.md) 使用既有 crawler；本次沒有重新蒐集資料。
