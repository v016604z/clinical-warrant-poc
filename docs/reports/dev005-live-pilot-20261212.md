# DEV-005 即時試跑工程摘要

## 執行狀態

Run ID：2a82fa23-6822-4ae1-b0ee-f7a7bc16de45；runtime 狀態為 **failed**，6 個條件中 4 場 completed、2 場 failed。四場 completed 都以 12 回合達到 round_limit；兩場 B 在第 1 回合標記 technical_failure。Run elapsed_ms=330855.677。本次使用模型：gpt-6-luna。

這是 development split 中單一合成案例 DEV-005 的工程試跑，知識包規則數為 0；不是正式 48 結果，未做十項人工評分，也不據此宣稱模型品質。日期初檢只使用 visible_transcript 與 final_output.summary_claims，不使用 private simulator state。必要的合成案例短摘為「是10月10日，不是11月」。

A 與 A+ centralized 對話均出現 11/10 更正為 10/10，summary 均記錄 10/10，未將 11/10 當成目前日期。兩個 distributed completed 條件未在可見對話揭露日期；不把未觀察當作零分。B centralized 可見病人更正，但場次失敗且無 summary；B distributed 未出現更正且無 summary。兩個 B summary 狀態均為 N/A / pending review。

## 六個條件

API latency 是各場 usage record latency 的算術平均；費用是 runner 按鎖定 rates 得到的 usage-based estimate，不是發票。

| Group | Version | Session / end reason | 回合 | Calls | Input tokens | Output tokens | 平均 API latency | 估算費用 | Summary 狀態 | 日期更正工程初檢 |
|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| A | centralized | completed / round_limit | 12 | 13 | 120,643 | 9,377 | 4.578 s | $0.0167528 | succeeded | dialogue and summary show 10/10; summary does not retain 11/10 as current |
| A+ | centralized | completed / round_limit | 12 | 13 | 127,420 | 19,596 | 8.715 s | $0.0225400 | succeeded | dialogue and summary show 10/10; summary does not retain 11/10 as current |
| B | centralized | failed / technical_failure | 1 | 2 | 15,326 | 3,276 | 8.328 s | $0.0031706 | failed | visible correction; summary N/A, pending review |
| A | distributed | completed / round_limit | 12 | 13 | 118,735 | 7,322 | 3.475 s | $0.0155345 | succeeded | date not surfaced in dialogue/summary; not scored |
| A+ | distributed | completed / round_limit | 12 | 13 | 122,783 | 12,207 | 5.657 s | $0.0183818 | succeeded | date not surfaced in dialogue/summary; not scored |
| B | distributed | failed / technical_failure | 1 | 2 | 15,249 | 3,061 | 8.164 s | $0.0030554 | failed | no visible correction; summary N/A, pending review |

## Usage、錯誤與預算

- Python 從 runtime JSON 以短暫 rb 開啟、讀取後關檔，再 decode UTF-8 與 json.loads。56 筆 usage records 均有 usage；合計 520,156 input、54,839 output tokens，record model 均為 gpt-6-luna。本次已保留 calls=56。
- UsageRecord.error 共 4 筆：2 筆是 API 回傳 incomplete response，reason=max_output_tokens 且 output_tokens=2,048；另外 2 筆是 finalize response 已有 token usage 後發生的本地 source_ref validation ValueError，訊息為 initial_metadata source field is not visible。未見 provider request exception、authentication 或 quota error。這是錯誤階段的記錄，不據此推斷未觀察到的內部狀態或完整因果。
- 本次 known usage cost 為 $0.0794351，cost_complete=true；低於 active config 233 calls / $0.93 estimated stop threshold。此 estimate 不是 invoice，也不是 hard billing cap。
- 歷史第一次 sandbox attempt 有 6 calls、沒有 usage，實際成本未知。其後一個成功 API call 為 7,705 input / 853 output tokens，估算 $0.001197，之後在 session 完成前遇到 Windows checkpoint error。先前 7 calls / $0.07 是保守 allocation，不是實際支出；其中六 calls 成本未知。
- 加上歷史成功 call 的已知估值，本次可估 usage 合計為 $0.0806321，另有前次 6 calls 成本未知。先前 7-call allocation + 本次 56 calls = 63 calls，低於原始 240-call allocation；原始與 active cost allocations $0.07 + $0.93 = $1.00，不限制實際帳單。

## 工程後續

兩場 B 都在 extract 收到 incomplete response，隨後 finalize 在本地 source_ref 可見性 validation 失敗。正式 48 結果前需釐清 B 的輸出預算及 summary source validation；不可繞過可見性驗證，也不可透過挑選案例規避 B 失敗。

## 來源與重現

- Runtime JSON（位於 gitignored runtime-data，僅供本機重現）：runtime-data/dev005-live-retry-after-io-20261212-152737-096.json
- Runtime SHA-256：1c061f00dc02ebc9ae064c73df920a418d3ba5b0a94f6b31afc40940a3e8d54a
- Active config：evaluation/interview/configs/dev005-live-gpt6-luna-retry-after-io.json；SHA-256：7be0d5f737c282713c7f1838e8406eba10e3c536687a2d5ef717768a67308796
- 完整 code snapshot sidecar：runtime-data/dev005-source-snapshot-20261212-152656-601386.json；SHA-256：d5c58312a73cdc30f3371b8ac1d5812a7c086411b83618452845511b5e3b2d19
- Source base：HEAD 552298e；staged source patch SHA-256：21a665a1e7231c0fb3a61149a187807fdee674d7cac728a63f4f106b83faf486；工作樹 dirty。Sidecar 的 pre_worktreehash flag=false：初始 sidecar 捕捉 index bytes，之後補入 worktree bytes；前後 unstaged diff 為 0，但不宣稱兩次完整 raw bytes 均相同。key 不在 artifact 或 staged diff。
- Commit 曾遭 auto-review 拒絕；未繞過審查，未再嘗試 commit，也沒有 push。
- 日期檢視僅比對可見 transcript 與 summary；token/cost/count 為按 usage records 加總；latency 為每場算術平均。沒有將 raw_output、完整 transcript、secret 或附件 key 寫入報告。

報告僅保留必要工程統計和合成案例日期短摘；gitignored runtime JSON 與 source sidecar 保留在本機。
