"""Write machine-readable detail and a short paired-results summary."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


def write_report(report: Mapping[str, Any], output_path: str | Path) -> tuple[Path, Path]:
    path = Path(output_path)
    markdown = path.with_suffix(".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or markdown.exists():
        raise FileExistsError("report path already exists")
    with path.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
        out.write("\n")
    lines = ["# 訪談實驗評分報告", "", f"Run ID：`{report['run_id']}`", "",
             "配對差異以 B − A+ 計算；兩種腳本版本等權。改善方向依指標解讀（高者佳指標正差為改善，低者佳指標負差為改善）。未完成標註維持 pending_review；本報告不做加權總分或顯著性檢定。", "",
             "## 配對指標", "", "| 指標 | 可配對個案數 | 平均差 | 中位數差 | 改善 | 相同 | 較差 | 狀態 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for name, value in report["paired_summary"].items():
        delta = "N/A" if value["mean_B_minus_A_plus"] is None else f"{value['mean_B_minus_A_plus']:.4f}"
        median = "N/A" if value["median_B_minus_A_plus"] is None else f"{value['median_B_minus_A_plus']:.4f}"
        lines.append(f"| {name} | {value['paired_case_count']} | {delta} | {median} | {value['improved_case_count']} | {value['tied_case_count']} | {value['worse_case_count']} | {value['status']} |")
    lines.extend(["", "## 場次與成本", "", "| 組別 | 排程 | 完成 | 失敗 | 預算耗盡 | 未執行 |", "| --- | ---: | ---: | ---: | ---: | ---: |"])
    for group, counts in report["run_accounting"]["by_group"].items():
        lines.append(f"| {group} | {counts['scheduled']} | {counts['completed']} | {counts['failed']} | {counts['budget_exhausted']} | {counts['not_executed']} |")
    cost = report["run_accounting"]
    lines.extend(["", f"已知成本小計：{cost['known_cost_subtotal']}；完整：{cost['cost_complete']}；預算保留額：{cost['budget_charge']}。", "",
                  "完整逐場分子／分母、pending 狀態與配對值請查看同名 JSON。"])
    markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, markdown
