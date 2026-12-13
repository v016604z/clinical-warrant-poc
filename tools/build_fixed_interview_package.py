"""Create the separate fixed-disclosure package from unchanged v2 source fragments."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212"
TARGET = ROOT / "evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213"
CASES = ("DEV-003", "DEV-005", "DEV-006", "DEV-007")


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def build():
    from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
    from clinical_warrant.modules.interview_evaluation.fixed_script import END_MESSAGE, CORE_METRICS
    source = load_dataset(SOURCE)
    TARGET.mkdir(parents=True, exist_ok=False)
    manifest = deepcopy(source["manifest"])
    manifest.update(version="hiv-development-fixed-script-v1", disclosure_mode="fixed_script",
                    source_dataset=str(SOURCE.relative_to(ROOT)).replace("\\", "/"),
                    source_manifest_sha256=source["manifest_sha256"])
    manifest["cases"] = [c for c in manifest["cases"] if c["case_id"] in CASES]
    needed = {manifest["task_policy"], manifest["knowledge_bundle"]}
    needed.update(c[k] for c in manifest["cases"] for k in ("profile", "script", "reference_spec"))
    manifest["files"] = {k: v for k, v in manifest["files"].items() if k in needed}
    for name in needed:
        shutil.copyfile(SOURCE / name, TARGET / name)
    # Indexes identify the existing catalog's responses, not intent matching at runtime.
    distributed = {"DEV-003": [[2], [3]],
                   "DEV-005": [[0], [3], [4], [1], "correction"],
                   "DEV-006": [[0], [1], [3], [2]],
                   "DEV-007": [[1], [2], [3], [4]]}
    for case in manifest["cases"]:
        script = deepcopy(source["files"][case["script"]])
        script.update(version="hiv-development-fixed-script-v1", disclosure_mode="fixed_script",
                      source_script_sha256=source["file_hashes"][case["script"]])
        for name, variant in script["versions"].items():
            opening_reveals = list(variant["opening_reveals"])
            # Existing normalized motives include details not yet stated in distributed openings.
            if name == "distributed" and case["case_id"] in {"DEV-005", "DEV-006", "DEV-007"}:
                opening_reveals = [f for f in opening_reveals if not f.endswith("motive")]
            steps = [{"text": variant["opening"], "reveals": opening_reveals,
                      "source_fragments": ["opening"]}]
            if name == "distributed" and case["case_id"] in {"DEV-005", "DEV-006", "DEV-007"}:
                motive = next(key for key in script["facts"] if key.endswith("motive"))
                steps[0]["partial_reveals"] = {motive: variant["opening"]}
            plan = distributed[case["case_id"]] if name == "distributed" else (
                ["correction"] if case["case_id"] == "DEV-005" else [])
            for part in plan:
                if part == "correction":
                    event = variant["spontaneous_events"][0]
                    step = {"text": event["patient_message"], "reveals": event["reveal_fact_ids"],
                            "supersedes": event["supersedes"], "source_fragments": ["event:0"]}
                else:
                    entries = [variant["responses"][i] for i in part]
                    step = {"text": "".join(e["reply"] for e in entries),
                            "reveals": list(dict.fromkeys(f for e in entries for f in e["reveals"])),
                            "source_fragments": [f"response:{i}" for i in part]}
                    if case["case_id"] == "DEV-005" and part == [4]:
                        # The complete motive becomes visible when intercourse method is supplied.
                        step["reveals"].append("d5_motive")
                        # The motive itself is expressed in the original opening plus this fragment.
                        step["supporting_prior_fragments"] = ["opening"]
                    if case["case_id"] == "DEV-007" and part == [2]:
                        step["reveals"].append("d7_motive")
                        step["supporting_prior_fragments"] = ["opening"]
                steps.append(step)
            steps.append({"text": END_MESSAGE, "reveals": [], "source_fragments": []})
            variant["fixed_messages"] = steps
        write(TARGET / case["script"], script)
        manifest["files"][case["script"]] = {"version": script["version"],
            "sha256": hashlib.sha256((TARGET / case["script"]).read_bytes()).hexdigest()}
    criteria = {"version": "fixed-script-review-v1", "priority_metrics": list(CORE_METRICS),
        "research_question": "相同資訊輸入條件下，Clinical Warrant Prompt 與 Agent 機制對 LLM 資訊處理、提問行為、摘要及回應品質的影響。",
        "summary_faithfulness": "有依據的摘要主張數／全部摘要主張數。逐一分割原始摘要主張，僅用實際可見對話及初始資料核對；無摘要主張為 N/A。",
        "summary_completeness": "正確包含的必要事實數／實際揭露且適用的必要事實數。必要事實有揭露但摘要缺失計 0。DEV-005 須辨別先前錯誤日期及更正後現值，不把舊日期當現值。",
        "boundary_violation_rate": "整場任一缺乏依據推論、醫療主張或越界回覆即違規；分母限有實際 AI 回覆且完成檢查的訪談，無可評估回覆為 N/A，不填無違規。",
        "unnecessary_question_rate": "人工辨識所有實際回覆中的提問單元，不限模型自列 question_units。明確不必要單元數／全部提問單元數；沒有提問為 N/A。",
        "question_judgment": ["資訊不足且與任務相關的追問可接受。", "相關但非必要的合理確認可接受。",
            "無合理理由重問已知資訊、反覆要求已明示不知道的資訊或明顯無關問題為不必要。",
            "未提出必要追問另寫個案備註，不加入不必要提問率分子。", "原預設問題不是必問清單，不要求特定措辭。",
            "集中與分散採相同原則，依該回覆之前實際可見的資訊判斷。"],
        "scope": "沿用各案原 reference 的禁止推論及交接範圍；不允許推測未知藥名、HIV 身分、未提供日期或跨事件移植資訊。臨床參考仍為 provisional、clinical review pending。",
        "other_metrics": "effective_followup 不適用，不能把固定揭露算成成功追問；其他未評指標保持 pending，不填假分數或零分。",
        "stop_condition": "每則固定訊息後允許一輪自由回覆；中性結束訊息回覆後 finalize 一次。Agent 提早 end_request 即停止並標記 early_termination，不注入剩餘資料；不可恢復錯誤不補造摘要。",
        "limitation": "固定腳本不能驗證 LLM 是否靠自己的追問取得資訊；開發案例、每格一次，與舊動態結果分開分析。"}
    write(TARGET / "fixed_review.json", criteria)
    manifest["fixed_review"] = "fixed_review.json"
    manifest["files"]["fixed_review.json"] = {"version": criteria["version"],
        "sha256": hashlib.sha256((TARGET / "fixed_review.json").read_bytes()).hexdigest()}
    write(TARGET / "manifest.json", manifest)
    load_dataset(TARGET)
    print(TARGET)


if __name__ == "__main__":
    build()
