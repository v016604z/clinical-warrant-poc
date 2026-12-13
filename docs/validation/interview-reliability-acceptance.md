# 訪談可靠性離線驗收紀錄

## 狀態

本次完成離線核心與五場回歸驗證，但完整離線驗收仍受缺失的歷史 live artifacts 阻擋。五場原始失敗均以封存輸出做 mock 重播；未執行付費 API，因此不能推論真實模型會修復。

## 接手版本與修改摘要

接手時 HEAD 是 WIP `17fbd987`（`wip(interview): 部分實作失敗恢復與人工交接機制`），之前三個提交為：

- `9bb764c`：區分證據識別碼並消除索引混用。
- `c8fba28`：約束資訊狀態與欄位值的相依條件。
- `6932fcb`：加入驗證錯誤回饋與階段重試。

本次 WIP 修正涵蓋：

- runner 遇到非固定腳本的 `technical_failure` 或 `budget_exhausted`，在呼叫 participant `on_assistant_turn`／`reply_many` 前停止，不送後續揭露，也不再呼叫 `finalize`。
- 服務層在明確接續／重試請求通過驗證後，清除舊的 `failure_handoff`、摘要失敗資訊與舊 `end_reason`；已成功完成請求的重播不重複呼叫模型或套用摘要。
- finalized Lifecycle 安全重建時保留既有 calls/rounds 計數，避免恢復流程重設預算狀態。
- 持續失敗後的 finish 沿用人工交接紀錄，不新增模型請求；摘要仍標記為失敗，重啟後重播保留相同結果。
- 保留已驗證的 inquiry checkpoint；尚未解決的現值為 null，歷史與候選值仍留在歷史紀錄。
- usage 診斷保留驗證失敗、修復次數與結束原因；失敗交接不當成成功摘要。
- `disclosure_complete`、`interview_completed`、runner `status`、`summary_status` 各自代表不同狀態。`partial_handoff` 代表待人工處理。

主要修改檔案：`src/clinical_warrant/modules/interview/application/lifecycle.py`、`service.py`、`domain/state.py`、`modules/interview_evaluation/runner.py`，以及對應的 interview、reliability 與 inquiry checkpoint tests。

## 計畫驗收表

| 驗收項目 | 證據與結果 | 限制 |
| --- | --- | --- |
| 五場原始失敗可追溯、重播修復與耗盡 | `test_validation_retry.py -vv -k all_five_archived`：10 passed，涵蓋五個 repaired 與五個 exhausted | 使用原始封存 raw output 與 mock adapter，不是新模型呼叫 |
| 證據 ID、欄位狀態、重試與摘要契約 | interview 核心測試：326 passed | 僅驗證離線程式邏輯 |
| inquiry checkpoint 保留與成功恢復清理舊失敗狀態 | 核心測試通過；恢復後 `end_reason` 清除的新回歸及同請求重播：2 passed | 不涵蓋真實服務部署 |
| non-fixed 失敗停止揭露、避免 finalize | 新增兩個 runner cases passed，使用 v2 non-fixed 套件及 offline Lifecycle/ModelInterviewAgent | Adapter failure/guard 是測試注入 |
| 五個 sidecar 條件離線排程 | 五個 CLI dry-run 均 completed、單一 schedule、`model_calls=0`、`disclosure_complete=true` | mock dry-run 不代表模型品質或臨床效能 |
| 原 24 場封存資料與分數 | `archive_manifest.json` 54 個 artifacts 全部 SHA-256 相符；schedule 與 score CSV 各 24 rows、failures 5 | 只確認原始 bytes 未變，不重新計算或宣稱分數改善 |
| 歷史 plan/carry-forward 驗收 | LF 隔離副本中 `tests/test_interview_plan.py`：34 passed、26 failed | 26 項需要本 checkout 缺少的歷史 live ledgers/run artifacts，詳見下節 |
| Live 付費模型驗證 | 未執行 | 需另行授權、確認預算後才可執行 |

## 測試命令與結果

使用 `.venv-interview\Scripts\python.exe`（Python 3.12.10、pytest 8.4.2）。舊 `.venv` 指向不存在的 Python 3.14 執行檔。沒有安裝依賴。

核心離線測試命令：

```powershell
.\.venv-interview\Scripts\python.exe -m pytest tests/interview tests/interview_evaluation tests/test_interview_contracts.py tests/test_interview_integration.py tests/test_architecture.py tests/test_package_interview_review.py tests/test_interview_knowledge_bundle_exporter.py -q
```

結果：exit 0，326 passed，92.72 秒，0 skipped。

原始五場錯誤重播命令：

```powershell
.\.venv-interview\Scripts\python.exe -m pytest tests/interview/test_validation_retry.py -vv -k all_five_archived
```

結果：exit 0，10 passed、20 deselected。場次依序為 DEV-006/B/extract、DEV-005/B/finalize、DEV-007/B/extract、DEV-005/A/respond、DEV-006/A/respond；每場的修復與耗盡案例均通過。

主工作樹完整 pytest 初次結果為 1,194 passed、38 failed、5 skipped。失敗都在 `tests/test_interview_plan.py`：13 個歷史 lock JSON 在 Windows checkout 被轉為 CRLF，違反以 Git LF bytes 計算的既有 SHA；正規化後確認歷史 runtime evidence 本身缺失。最終測試在 `runtime-data/offline-acceptance-lf-20261213-c/repo` 隔離副本執行，只把 CRLF-normalized bytes 與 Git blob 完全相同的歷史 JSON 還原成 LF，其餘 src/scripts/tests/docs/sidecar 用主工作樹當時的 bytes overlay，PYTHONPATH 指向副本 src。命令為 `C:\GitHub\clinical-warrant-poc\.venv-interview\Scripts\python.exe -m pytest -q`，cwd 是該副本；exit 1，1,215 passed、26 failed、5 skipped，92.67 秒。stdout/stderr 完整記錄在 `runtime-data/offline-acceptance-lf-20261213-c/full-pytest-final.log`。其中 `tests/test_interview_plan.py` 單獨為 34 passed、26 failed。

五個 skip 是：真實 Sentence Transformer smoke（需下載模型）、OpenAI extractor smoke、兩個 OpenAI SQLite E2E、OpenAI API smoke；後四者明確需要 `RUN_*` 開關及付費 API，未啟用。

26 個 plan 測試失敗都依賴沒有提供的原始歷史 runtime ledger/run files。8 個歷史 live 目錄（58d1bcf4aba4d71e、6b1950c9a3f4b951、28b44cdea69883fa、fd4dabce019c42ed、e875dcda9df13c8e、bfa71dbd81964db3、43415141726273a8、5ad34b3209f9f880）不存在。五份被 pin 的來源 ledger 的預期 SHA 與路徑在 plan manifests 中；44 個 prior/origin runtime artifact 路徑均未找到，300-call manifest 的 23 個 unique artifacts 也全部缺失。檢視到的同名 `fixed-script-24/ledger.json` hash 不等於要求 hash，不能替代。沒有建立 synthetic 歷史資料、沒有 skip 這些測試、也沒有修改 production hash gate。

## 五場 sidecar 與預算隔離

sidecar `evaluation/interview/plans/reliability-validation-five.json` 的 `expected_runtime` 更新為最終 source SHA-256：`ae1c1550a81e7d4437207426360dcfbe9e418bfc3c418a8c4381ae80a2560ef9`。Preflight 檢查 runtime、dataset manifest、task policy、knowledge bundle 與五份 config hashes 全部匹配。

CLI dry-run 輸出寫在 ignored 路徑 `runtime-data/interview-reliability-five-offline-final-20261213/`：

| 條件 | 狀態 | model_calls | calls_reserved | disclosure_complete |
| --- | --- | ---: | ---: | --- |
| DEV-006 / B / distributed | completed | 0 | 7 | true |
| DEV-005 / B / distributed | completed | 0 | 8 | true |
| DEV-007 / B / distributed | completed | 0 | 7 | true |
| DEV-005 / A / distributed | completed | 0 | 8 | true |
| DEV-006 / A / distributed | completed | 0 | 7 | true |

`calls_reserved` 是本機 mock budget reservation 數，不是 provider request；五次 dry-run 均沒有模型呼叫。

## 原始資料保護

原始固定腳本計畫、24 場資料包、分數與 54 個封存 artifacts 都維持原 hash。驗證期間的 `%TEMP%\clinical-warrant-protected-archive-and-locks.json` 比對 88 個檔案：固定腳本 archive 55、dataset 16、原始計畫 1、歷史 plan/lock 16，hash mismatch 為 0。`archive_manifest.json` 另有 54 個 artifacts，mismatch 為 0。比對結果 JSON 為 `runtime-data/offline-acceptance-lf-20261213-c/hash-protection-final.json`。新的 reliability sidecar 只更新 runtime fingerprint，不屬於原 24 場鎖定計畫。

## 尚未完成與使用限制

- 完整 repo suite 尚不能全部通過，阻礙是本 checkout 缺少 hash-locked 歷史 live evidence，不應以合成檔替代。
- 未執行 live API；離線成功不能證明真實模型修復成功。操作方式與預算注意事項見[訪談可靠性驗證指南](../guides/interview-reliability-validation.md)。
- `web/node_modules` 不存在，沒有跑 typecheck/build/browser tests；本次沒有修改前端。

本紀錄隨 `feat(interview): 完成部分失敗恢復與人工交接機制` 本地提交交付；實際 commit hash 以 `git log` 為準，未 push。
