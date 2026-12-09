# HIV 空窗期 PoC 固定資料

本資料夾保存固定 CDC 參考規則及 12 筆合成情境，供 PoC 使用。目前包含 fixture 驗證、獨立 gold 計算、Case Sufficiency policy、兩組 Agent 及多輪實驗 runner。

完整研究設計與 Commit 範圍見[計畫書](../../docs/plans/clinical-warrant-window-period-poc-plan.md)。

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

## Commit 1 fixture-only 驗收記錄（歷史）

在安裝專案開發相依套件的虛擬環境中執行，不需要模型、網路或 OpenAI API：

```powershell
# 先在專案虛擬環境安裝開發相依套件
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest -q tests/test_window_period_poc_evaluation.py tests/test_context_intake_evaluation.py tests/test_evaluation.py
```

Commit 1 fixture-only tests 使用 Python 3.14.2、pytest 8.4.2，實測 `58 passed`、exit code 0、0.87 秒；pytest 曾顯示 `.pytest_cache` 無法寫入 `nodeids` 的 Permission denied 警告，未造成測試失敗。這組結果只涵蓋當時的 fixture/evaluator 範圍，不是 Commit 5 回歸測試或全套 pytest 結果，也不代表真實模型表現。另以 Python AST 與獨立 stdlib 驗算檢查 12 筆資料、規則、遮蔽及 gold，全部通過。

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

## 兩組 Agent（Commit 3）

`clinical_warrant.modules.window_period_poc.agents` 提供 `StandardAgent(adapter=adapter, rules=rules)` 與 `CaseSufficiencyAgent(adapter=adapter, rules=rules, classifier=classifier, registry=registry)`；`rules` 是整份 `reference_rules.json` 物件，`registry` 可省略以載入既有 14 類。兩組必須注入使用相同模型與生成設定的既有 `OpenAIResponsesAdapter`；離線測試則注入 fake adapter，不需讀取金鑰或呼叫 API。B 的分類器沿用 `build_intake_question_classifier(threshold=...)`，門檻須由呼叫端明確提供，不以正式十二題調整。

每個案例、組別及 repetition 建立獨立 Agent 實例，呼叫 `process_turn(message)`。Agent 僅接受當輪可見文字，不接受整筆 fixture。兩組共用相同任務、固定前提及四方法規則文字；A 只接收這些資訊與自身對話歷史，B 再沿用 Category Registry、既有具原文證據驗證的 `OpenAIExtractor`、型別解析、`CaseState` 與 policy。B 僅首輪分類，後續短句維持相同類別及個案；非 `window_period` 或 unknown 以 `classification_mismatch` 結束。規則與前提各段均小於 extractor 的 500 字元限制，完整提供兩組。

`process_turn` 回傳不可變的 `AgentTurnResult`，其 `response` 為共同四欄回應（`judgment`、`action`、`requested_field`、`message`），失敗時為 `None`。`raw_response` 保留原始 provider 文字，B 包含未移除的 evidence；`error_code` 與安全的 `error_message` 記錄格式、分類、API、擷取、policy 或欄位衝突錯誤，技術失敗不算合法 `abstain`。`classification` 與 `case_state` 保存該輪快照，B 僅在全部擷取、正規化與 policy 成功後更新個案欄位。既有值衝突不會自動覆蓋，非法回應不會修成正確答案。

兩組公開 `history`、`turns` 與 `finished`；B 另公開 `case_state`、`classification`、`classification_threshold` 與 `registry_version`。`parse_agent_response(raw)` 驗證嚴格 JSON、四欄結構與跨欄一致性；自然語句是否與指定欄位一致及是否有超出任務的醫療主張，仍需檢視保留原文。`answer`、`abstain` 或技術失敗會結束實例；再次呼叫會拒絕，應為新案例建立新實例。三回合限制、使用者回覆器與指標報表由下述 runner 統一處理。token usage、latency 等沿用呼叫端 adapter 的既有 `on_response` callback。

新增 Agent 的離線驗證指令：

```powershell
$env:PYTHONPATH = "src"
$env:RUN_CONTEXT_INTAKE_OPENAI_SMOKE = "0"
$env:RUN_OPENAI_API_SMOKE = "0"
$testTempPath = Join-Path (Get-Location) (".pytest-commit3-" + [guid]::NewGuid().ToString("N"))
python -m pytest -q tests/test_window_period_poc_agents.py tests/test_window_period_poc_policy.py tests/test_window_period_poc_evaluation.py tests/test_context_intake_openai_extractor.py tests/test_context_intake_extraction.py tests/test_openai_adapter.py tests/test_context_intake_classifier.py tests/test_category_registry.py tests/test_context_intake_state.py tests/test_warrant.py -p no:cacheprovider --basetemp $testTempPath
```

2026-12-08 使用 Python 3.12.6、pytest 8.4.2，以相同十個測試檔、停用 cache 並指定全新 workspace 暫存目錄，在 sandbox 外驗收為 `285 passed, 2 skipped in 1.02s`、exit code 0；其中新增 Agent 測試共 72 項。兩個 skipped 為上述開關未啟用的計費 API smoke。本階段使用 fake client 進行離線驗證，未執行 live API；未執行全套 pytest。若 sandbox 的 Windows 暫存 ACL 阻擋既有 `tmp_path` 測試，依 Commit 2 驗收方式在核准環境執行。

## 多輪對照實驗（Commit 4）

在 repo 根目錄執行，預設為無外部請求的 dry-run，不需要模型、OpenAI SDK 或金鑰：

```powershell
python scripts/run_window_period_poc.py --mode dry-run
```

每次依固定順序排定十二題、兩組各一場，共 24 場，逐題交替兩組先後；`--repeat 3` 為 72 場，每場建立獨立 Agent。補問只揭露 `requested_field` 的資訊；已知欄位重複原資訊，其他未知回覆「沒有提供這項資訊」。最多三個 assistant 回合，第三輪仍補問記 `turn_limit_exceeded`。`answer`、`abstain` 或技術失敗終止該場，`completed` 僅表示正常終止，不代表判斷正確。

dry-run 使用刻意中性的 scripted adapter：Standard 固定合法 `undetermined/abstain`；Case Sufficiency 使用假分類器與不擷取事實的假 provider 回應，再執行既有真實 parser、個案狀態及 policy。因此會展示 abstain、不必要／重複補問及三回合上限；模擬數字不估計真實模型表現，也不表示實驗組優於對照組。報告標示 `real_model=false`、`classifier_real_model=false`、`external_api_calls=0`，模型／分類門檻／tokens 未實測處不填造數字。

live 模式需要明確外傳與支出授權、指定共同模型、固定分類門檻及正整數請求上限；`--max-api-calls` 是請求數上限，不是金額上限。範例介面如下，門檻須來自既有設定或獨立開發資料，不以正式十二題調整：

```powershell
python scripts/run_window_period_poc.py --mode live --repeat 1 --model <configured-model> --threshold <fixed-threshold> --allow-external-synthetic-health-data --max-api-calls 72
```

live 旗標驗證通過後才建立既有 OpenAI adapter，沿用其 `.env`／程序環境讀取方式，兩組使用相同模型及支援設定。程式明確固定 SDK `max_retries=0`，在每次 provider 請求前檢查並計數，失敗請求也計入。用完全局預算停止後續請求，剩餘排定案例仍以 `not_started` 保留在指標分母；進行中的案例停止原因為 `api_budget_exhausted`。未知格式、API／分類／擷取錯誤不會轉成合法拒答或正確答案。

預設輸出為 `evaluation-runs/window-period-poc/run-<UTC時間及唯一ID>/`，可用 `--output <directory>` 改變父目錄。每次在暫存目錄備妥下列四檔後一次發布，既有 run（包括空目錄）一律拒絕覆寫：

| 檔案 | 內容 |
|---|---|
| `summary.json` | 兩組四主指標與分子／分母、三種 condition、混淆矩陣、有效／完成／失敗數；metadata 記錄模式、實際設定與回應模型、分類門檻、Registry／prompt 版本、資料與程式 hash、timeout／retry、請求上限及實際開始／未開始的排程 |
| `predictions.jsonl` | 每場逐輪訊息、原始及合法結構化回應、實際揭露欄位、當輪獨立 gold、分類與個案快照、API metadata |
| `errors.jsonl` | 技術錯誤、判斷／補問錯誤、重複補問、回合或預算上限等安全原因 |
| `comparison.md` | 四主指標、三種資訊情境、最終正確解決、未完成數、代表案例及解讀限制 |

第一輪準確率的分母是全部排定案例，無效／未開始不算正確；貿然回答率統計初始不可判斷案例在任一資訊仍不足回合猜答的比例；不必要補問率統計初始可判斷案例第一輪仍補問的比例；平均回合只計實際開始的案例並另列完成數。最終正確解決要求當輪資訊已足夠且答案同時符合當輪與完整 gold，不能把猜中隱藏完整答案算成功。分母零為 `null`／N/A。gold 始終依實際揭露欄位由獨立 evaluator 計算，不使用 B 的擷取結果或 policy。

Commit 4 離線驗證：

```powershell
$env:PYTHONPATH = "src"
$env:RUN_CONTEXT_INTAKE_OPENAI_SMOKE = "0"
$env:RUN_OPENAI_API_SMOKE = "0"
$testTempPath = Join-Path (Get-Location) (".pytest-commit4-" + [guid]::NewGuid().ToString("N"))
python -m pytest -q -p no:cacheprovider --basetemp $testTempPath tests/test_window_period_poc_runner.py tests/test_window_period_poc_evaluation.py tests/test_window_period_poc_agents.py tests/test_window_period_poc_policy.py tests/test_openai_adapter.py tests/test_evaluation.py tests/test_context_intake_openai_extractor.py
```

2026-12-08 以上七個測試檔實測 `274 passed, 2 skipped in 1.14s`，其中 runner 整合測試 40 項；兩個 skipped 為未啟用的計費 API smoke。測試涵蓋獨立手算指標、錯誤輸出、三輪上限、預算停止及未執行分母、跨個案／回合 metadata 隔離，以及使用 fake client 的 live 旗標、SDK 零重試與分類模型初始化失敗接線。未執行全套 pytest 或真實 API。

2026-12-08 預設 dry-run 產生了兩次可重現的本機報告，run ID、指標與缺失項目見[Commit 5 驗收摘要](../../docs/results/window-period-poc/validation.md)。早前曾記錄的 `run-20261208T032354Z-e2a7f12c4a` 目錄在本次核對時不存在；新 run 位於 `.gitignore` 排除的 `evaluation-runs/`，不納入版本控制。這些 scripted 結果只驗證流程，不是模型成效實驗結果。

## Commit 5 回歸驗收

Commit 5 的驗收結果與完整測試分類見[驗收摘要](../../docs/results/window-period-poc/validation.md)：兩次 dry-run 可重現、離線 PoC 與 architecture tests 通過；全套 pytest 因 checkout 缺少既有 CDC QA／manifest 快照而仍有 7 failures、16 errors。摘要列出修正前後結果、缺少的資料路徑及解讀限制。

## SHA-256（固定資料檔）

- `reference_rules.json`: `F5727BCADF31D7558F664354E65FA890BD8357373D0308369ECC909EB3D94A99`
- `cases.jsonl`: `F0D1D3A6F3D7154EA5330235B810E95A08A2F6A3EDD866A6B82F4947F7F5D2FA`
