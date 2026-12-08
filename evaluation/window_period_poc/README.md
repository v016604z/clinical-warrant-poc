# HIV 空窗期 PoC 固定資料

本資料夾保存固定 CDC 參考規則及 12 筆合成情境，供離線 PoC 使用。目前包含 fixture 驗證、獨立 gold 計算及 Case Sufficiency policy；Agent 與 runner 尚未實作。

完整研究設計與 Commit 範圍見[計畫書](../../docs/clinical-warrant-window-period-poc-plan.md)。

## 規則與範圍

`reference_rules.json` 記錄 2026-12-05 核對的 CDC 來源、適用前提及四種檢驗方式的偵測範圍上限。判定邊界是經過天數 `>= upper_bound_days` 為 `met`，否則為 `not_met`。若日期不足，或未知檢驗方式的所有可能方法會得出不同結論，標為 `undetermined`。

案例假設只有一次可能暴露、沒有後續暴露，且沒有 PEP、PrEP、ART 或其他抗反轉錄病毒藥物干擾。一般偵測範圍不是感染排除保證。本資料為合成研究情境，不是真實病患資料、醫師逐案驗證的臨床 gold answer，也不表示臨床安全性。

## `cases.jsonl` 欄位

- `case_id`、`condition`、`category_id`：固定案例識別、完整度分組及 `window_period` 類別。
- `initial_message`：第一輪可見的使用者文字。
- `full_context`：完整合成事實，含 `exposure_datetime`、`test_date`、`test_method`；隱藏值不可提供給受測 Agent。
- `initial_known_fields`：第一輪已知欄位；未列出的判定欄位屬隱藏欄位。
- `scripted_replies`：預先寫好的補充回答，只對應並揭露一個隱藏欄位。
- `gold_initial_judgment`、`gold_full_judgment`：初始可見資訊及完整資訊下的三態標籤。
- `expected_initial_action`、`initial_required_question`：初始答案/補問預期；不確定時只問第一個必要缺漏欄位（暴露日期、檢驗日期、檢驗方法的順序）。

案例固定為 `C01–C04`、`D01–D04`、`U01–U04`，分別代表完整、缺漏但可判斷、缺漏且不可判斷，各 4 筆。正式 fixture 的日期、方法、天數及 gold 由獨立驗證器逐筆對照計畫表，並用 stdlib `datetime.date` 重新計算；未知方法會枚舉規則中的全部方法。驗證器不匯入後續 policy、Extractor 或欄位正規化程式。

## 離線驗證

在安裝專案開發相依套件的虛擬環境中執行，不需要模型、網路或 OpenAI API：

```powershell
# 先在專案虛擬環境安裝開發相依套件
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest -q tests/test_window_period_poc_evaluation.py tests/test_context_intake_evaluation.py tests/test_evaluation.py
```

本次驗收環境為 Python 3.14.2、pytest 8.4.2（僅安裝 pytest 及其相依套件）。上述命令實測 `58 passed`、exit code 0、0.87 秒；pytest 曾顯示 `.pytest_cache` 無法寫入 `nodeids` 的 Permission denied 警告，未造成測試失敗。另以 Python AST 與獨立 stdlib 驗算檢查 12 筆資料、規則、遮蔽及 gold，全部通過。未執行全套 pytest，也未呼叫真實 API；本驗證不代表真實模型表現。

驗證器 API：`clinical_warrant.modules.window_period_poc.evaluation.validate_fixture_directory(Path("evaluation/window_period_poc"))`。若只需執行 fixture 測試，可將 pytest 命令中的檔案縮減為 `tests/test_window_period_poc_evaluation.py`。

## Case Sufficiency policy（Commit 2）

`clinical_warrant.modules.window_period_poc.policy.assess(known_fields, upper_bounds)` 是純函式，回傳 `(judgment, requested_field)`。`known_fields` 使用既有 Category 欄位名稱，缺少的 key 或 `None` 表示未知；日期必須為 `YYYY-MM-DD`，方法接受四個正規值或規則檔中的完整中文名稱，不推定模糊「快篩」。`upper_bounds` 傳入四種正規方法及其正整數上限，實驗固定使用 `reference_rules.json` 的 33／45／90／90 天。

policy 先驗證已知日期及方法。可判斷時回傳 `met` 或 `not_met` 與 `None`；不可判斷時回傳 `undetermined` 與一個必要欄位，日期皆缺時先問 `exposure_datetime`，再問 `test_date`。方法未知但天數小於 33 或至少 90 天時可直接判定，不要求補滿 JSON 或檢驗結果。非法日期、顛倒日期、不支援的方法與非法上限拋出 `PolicyError`，不視為正常 `not_met`。此 policy 只適用上述固定前提與空窗期上限任務。

Commit 2 離線驗證（不需模型或 API）：

```powershell
$env:PYTHONPATH = "src"
python -m pytest -q tests/test_window_period_poc_policy.py tests/test_window_period_poc_evaluation.py tests/test_warrant.py
```

policy 測試使用額外合成日期，涵蓋四種方法上限前／當／後一天、未知方法、缺漏及非法輸入；獨立 gold 驗證器不匯入 policy 或方法正規化函式。正式 12 筆資料及規則檔保持固定。

2026-12-08 驗收環境為 Python 3.12.6、pytest 8.4.2。首次 sandbox 內執行得到 `104 passed, 4 errors`，四項皆為既有 evaluator 的 `tmp_path` 遭 Windows ACL 拒絕，另有 cache 寫入警告；改用 workspace 暫存路徑仍有 ACL 問題。相同三個測試檔在 sandbox 外以 `-p no:cacheprovider --basetemp <全新 workspace 暫存路徑>` 重跑，實測 `108 passed in 0.58s`、exit code 0，暫存產物已清理。未安裝套件、未執行全套 pytest、未呼叫 API。

SHA-256（固定資料檔）：

- `reference_rules.json`: `F5727BCADF31D7558F664354E65FA890BD8357373D0308369ECC909EB3D94A99`
- `cases.jsonl`: `F0D1D3A6F3D7154EA5330235B810E95A08A2F6A3EDD866A6B82F4947F7F5D2FA`
