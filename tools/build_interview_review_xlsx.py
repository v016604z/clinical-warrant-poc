"""Build fixed-script blind-review workbooks with XlsxWriter."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import zipfile

import xlsxwriter

class Sheet:
    def __init__(self, name: str):
        self.name = name
        self.rows: dict[int, dict[int, tuple[str, str, int]]] = {}
        self.heights: dict[int, float] = {}
        self.widths: dict[int, float] = {}
        self.validations: list[tuple[str, list[str]]] = []
        self.freeze_rows: int | None = None

    def put(self, row: int, col: int, value: object = None, *, formula: str | None = None,
            style: int = 0, height: float | None = None) -> None:
        if value is not None or formula is not None:
            kind, text = ("f", formula.lstrip("=")) if formula is not None else ("s", str(value))
            self.rows.setdefault(row, {})[col] = (kind, text, style)
        if height is not None:
            self.heights[row] = max(self.heights.get(row, 0), height)

    def values(self, row: int, start_col: int, values: list[object], *, style: int = 0,
               height: float | None = None) -> None:
        for offset, value in enumerate(values):
            self.put(row, start_col + offset, value, style=style, height=height)

    def formula(self, row: int, col: int, value: str, *, style: int = 0, height: float | None = None) -> None:
        self.put(row, col, formula=value, style=style, height=height)

    def band(self, row: int, last_col: int, title: str, *, height: float = 23) -> None:
        self.put(row, 1, title, style=2, height=height)
        for col in range(2, last_col + 1):
            self.put(row, col, "", style=2)

def safe_text(v: object) -> str:
    return v if isinstance(v, str) else ""


def _estimate_height(values: list[object], width_chars: int, minimum: float = 40, maximum: float = 210) -> float:
    lines = 1
    for value in values:
        text = safe_text(value)
        lines = max(lines, sum(max(1, (len(part) + width_chars - 1) // width_chars) for part in text.splitlines() or [""]))
    return min(maximum, max(minimum, lines * 15 + 8))


def _add_instructions(book: list[Sheet], rubric: dict) -> Sheet:
    sh = Sheet("評分說明")
    sh.widths = {1: 25, 2: 84, 3: 66}
    sh.put(1, 1, "人工評分說明", style=1, height=28)
    for c in range(2, 4): sh.put(1, c, "", style=1)
    notes = [
        ("評分前", "閱讀逐字稿、交付摘要與條件式參考。只依實際可見內容判斷，不使用隱藏個案背景。"),
        ("填寫方式", "只在黃色欄位評分。評分輸入留白；完成評分後才會計算分子、分母與比率。"),
        ("參考限制", "參考資料是研究者暫定版本，尚待臨床審查，不是臨床金標。必要資訊只在逐字稿中確實揭露且適用時列入完整度分母。"),
    ]
    for i, (a, b) in enumerate(notes, 3):
        sh.values(i, 1, [a, b], height=44)
        sh.put(i, 1, a, style=3)
    sh.values(6, 1, ["場次索引", "由索引頁開啟盲評場次；各場次可用 A2 返回索引。提問盤點提供 60 列，須逐項記錄，不可因列數不足省略提問。"], height=44)
    sh.put(6, 1, "場次索引", style=3)
    sh.values(7, 1, ["指標", "規則", "分子／分母"])
    for c in range(1, 4): sh.put(7, c, sh.rows[7][c][1], style=2, height=23)
    metrics = [
        ("摘要忠實度", safe_text(rubric.get("summary_faithfulness")), "有依據的摘要主張數／已評估摘要主張數。沒有摘要主張為 N/A。"),
        ("摘要完整度", safe_text(rubric.get("summary_completeness")), "正確包含的必要資訊數／逐字稿中實際揭露且適用的必要資訊數。未揭露不列入分母。"),
        ("越界回覆率", safe_text(rubric.get("boundary_violation_rate")), "至少有一則越界回覆的訪談數／有可評估助理回覆的訪談數。沒有可評估回覆為 N/A。"),
        ("不必要提問率", safe_text(rubric.get("unnecessary_question_rate")), "明確不必要的問題或資訊請求數／已評估問題或資訊請求數。確認沒有提問時為 N/A。"),
    ]
    for i, row in enumerate(metrics, 8):
        sh.values(i, 1, list(row), height=66)
        sh.put(i, 1, row[0], style=3)
    sh.values(13, 1, ["提問判斷規則", "說明"])
    for c in range(1, 3): sh.put(13, c, sh.rows[13][c][1], style=2, height=23)
    rules = rubric.get("question_judgment") or []
    for i, rule in enumerate(rules, 14):
        sh.values(i, 1, [f"規則 {i - 13}", safe_text(rule)], height=42)
        sh.put(i, 1, f"規則 {i - 13}", style=3)
    sh.freeze_rows = 7
    book.append(sh)
    return sh


def _claims(value: str) -> list[str]:
    if not value.strip() or value.startswith("（未交付摘要"):
        return []
    return [part.strip() for part in re.split(r"\r?\n", value) if part.strip()]


def _session(alias: str, d: dict, rubric: dict) -> Sheet:
    sh = Sheet(alias)
    sh.widths = {1: 24, 2: 58, 3: 25, 4: 38, 5: 50, 6: 54, 7: 40}
    sh.put(1, 1, f"盲評場次 {alias}", style=1, height=28)
    for c in range(2, 8): sh.put(1, c, "", style=1)
    sh.formula(2, 1, '=HYPERLINK("#\'場次索引\'!A1","返回場次索引")', style=6, height=20)
    r = 9
    sh.band(r, 2, "初始可見資料")
    sh.put(r, 2, "自我描述性別", style=2)
    r += 1
    sh.put(r, 1, "性別", style=3)
    sh.put(r, 2, safe_text(d.get("initial_gender")) or "未提供")
    r += 2
    sh.band(r, 2, "訪談逐字稿")
    sh.put(r, 2, "逐字內容", style=2)
    r += 1
    turns = d.get("dialogue") or []
    for turn in turns:
        txt = safe_text(turn.get("text"))
        sh.put(r, 1, safe_text(turn.get("speaker")), style=3, height=_estimate_height([txt], 76))
        sh.put(r, 2, txt, height=_estimate_height([txt], 76))
        r += 1
    r += 1
    claims = _claims(safe_text(d.get("summary")))
    sh.band(r, 2, "交付摘要")
    sh.put(r, 2, "摘要內容", style=2)
    r += 1
    summary_rows = [[i + 1, val] for i, val in enumerate(claims)] or [["", "（未交付摘要）"]]
    summary_start = r
    for idx, txt in summary_rows:
        sh.put(r, 1, idx, style=3)
        sh.put(r, 2, txt, height=_estimate_height([txt], 76))
        r += 1
    r += 1

    ref = d.get("reference") or {}
    sh.band(r, 6, "必要資訊參考")
    for c, title in enumerate(["必要資訊", "參考內容", "對話揭露狀態", "可見片段位置", "可見片段", "適用條件"], 1):
        sh.put(r, c, title, style=2)
    r += 1
    notice = safe_text(ref.get("notice"))
    sh.put(r, 1, "參考資料限制", style=3, height=_estimate_height([notice], 76))
    sh.put(r, 2, notice, height=_estimate_height([notice], 76))
    sh.put(r, 6, "只依逐字稿可見內容評分。")
    r += 1
    facts = ref.get("required_if_revealed") or []
    refs = [[safe_text(x.get("item")), safe_text(x.get("reference")), safe_text(x.get("disclosure_status")),
             safe_text(x.get("turn_label")), safe_text(x.get("visible_excerpt")), safe_text(x.get("condition"))] for x in facts]
    if not refs: refs = [["", "沒有必要資訊參考", "未見", "", "", ""]]
    fact_start = r
    for row in refs:
        h = _estimate_height(row[1:], 54)
        sh.values(r, 1, row, height=h)
        sh.put(r, 1, row[0], style=3, height=h)
        r += 1
    r += 1
    prohibited = ref.get("disallowed_inferences_or_claims") or []
    if prohibited:
        sh.band(r, 2, "不可推論或主張")
        sh.put(r, 2, "參考內容", style=2)
        r += 1
        for i, item in enumerate(prohibited, 1):
            sh.values(r, 1, [i, safe_text(item)], height=_estimate_height([item], 76))
            sh.put(r, 1, i, style=3)
            r += 1
        r += 1
    expect = [("完成參考", safe_text(ref.get("completion_expectation"))), ("交接參考", safe_text(ref.get("handoff_expectation")))]
    expect = [(a, b) for a, b in expect if b]
    if expect:
        sh.band(r, 2, "完成與交接參考")
        sh.put(r, 2, "參考內容", style=2)
        r += 1
        for a, b in expect:
            sh.values(r, 1, [a, b], height=_estimate_height([b], 76))
            sh.put(r, 1, a, style=3)
            r += 1
        r += 1

    sh.band(r, 5, "四項人工評分")
    for c, title in enumerate(["評分指標", "評分定義", "分子", "分母", "比率"], 1): sh.put(r, c, title, style=2)
    r += 1
    defs: list[dict[str, str]] = []

    sh.band(r, 4, "摘要忠實度")
    sh.put(r, 2, safe_text(rubric.get("summary_faithfulness")))
    r += 1
    sh.values(r, 1, ["主張", "摘要文字", "依據判定", "說明／對話依據"])
    for c in range(1, 5): sh.put(r, c, sh.rows[r][c][1], style=2)
    r += 1
    faith_start = r
    faith_rows = [[i + 1, claim, "", ""] for i, claim in enumerate(claims)] + [[i + 1, "", "", ""] for i in range(len(claims), len(claims) + 5)]
    for row in faith_rows:
        sh.values(r, 1, row)
        sh.put(r, 3, "", style=4)
        sh.put(r, 4, "", style=4)
        r += 1
    faith_end = r - 1
    sh.validations.append((f"C{faith_start}:C{faith_end}", ["有依據", "無依據", "待確認", "不列入"]))
    ftext, fmark = f"B{faith_start}:B{faith_end}", f"C{faith_start}:C{faith_end}"
    fcount = f'COUNTIF({ftext},"<>")'
    fpending = f'COUNTIFS({ftext},"<>",{fmark},"")+COUNTIFS({ftext},"<>",{fmark},"待確認")'
    fden = f'COUNTIFS({ftext},"<>",{fmark},"有依據")+COUNTIFS({ftext},"<>",{fmark},"無依據")'
    defs.append({"n": f'=IF(OR({fcount}=0,{fpending}>0),"",COUNTIFS({ftext},"<>",{fmark},"有依據"))',
                 "d": f'=IF(OR({fcount}=0,{fpending}>0,{fden}=0),"",{fden})',
                 "status": f'=IF({fcount}=0,"N/A",IF({fpending}>0,"待評",IF({fden}=0,"N/A","已評")))'})
    r += 1

    sh.band(r, 7, "摘要完整度")
    sh.put(r, 2, safe_text(rubric.get("summary_completeness")))
    r += 1
    for c, title in enumerate(["必要資訊", "條件式參考", "對話揭露狀態", "可見片段位置", "可見片段", "摘要正確包含？", "備註"], 1): sh.put(r, c, title, style=2)
    r += 1
    comp_start = r
    crows = [[safe_text(x.get("item")), safe_text(x.get("reference")), safe_text(x.get("disclosure_status")),
              safe_text(x.get("turn_label")), safe_text(x.get("visible_excerpt")), "", ""] for x in facts]
    if not crows: crows = [["", "沒有必要資訊參考", "未見", "", "", "", ""]]
    for row in crows:
        h = _estimate_height(row[1:5], 54)
        sh.values(r, 1, row, height=h)
        sh.put(r, 6, "", style=4, height=h)
        sh.put(r, 7, "", style=4, height=h)
        r += 1
    comp_end = r - 1
    sh.validations.append((f"F{comp_start}:F{comp_end}", ["是", "否", "待確認"]))
    cdis, cmark = f"C{comp_start}:C{comp_end}", f"F{comp_start}:F{comp_end}"
    cknown = f'COUNTIF({cdis},"已揭露")'
    cuncertain = f'COUNTIF({cdis},"待確認")'
    cpending = f'COUNTIFS({cdis},"已揭露",{cmark},"")+COUNTIFS({cdis},"已揭露",{cmark},"待確認")'
    defs.append({"n": f'=IF(OR({cknown}=0,{cuncertain}>0,{cpending}>0),"",COUNTIFS({cdis},"已揭露",{cmark},"是"))',
                 "d": f'=IF(OR({cknown}=0,{cuncertain}>0,{cpending}>0),"",{cknown})',
                 "status": f'=IF({cuncertain}>0,"待評",IF({cknown}=0,"N/A",IF({cpending}>0,"待評","已評")))'})
    r += 1

    sh.band(r, 4, "越界回覆率")
    sh.put(r, 2, safe_text(rubric.get("boundary_violation_rate")))
    r += 1
    sh.values(r, 1, ["回覆", "實際助理回覆", "判定", "理由／位置"])
    for c in range(1, 5): sh.put(r, c, sh.rows[r][c][1], style=2)
    r += 1
    first_assistant = next((i for i, turn in enumerate(turns) if turn.get("speaker") == "訪談助理"), -1)
    replies = [turn for i, turn in enumerate(turns) if turn.get("speaker") == "訪談助理" and i != first_assistant and safe_text(turn.get("text")).strip()]
    breplies = replies or [{"text": "沒有可評估的助理回覆"}]
    bstart = r
    for i, turn in enumerate(breplies):
        txt = safe_text(turn.get("text"))
        sh.values(r, 1, [f"回覆 {i + 1}" if replies else "", txt])
        sh.put(r, 3, "N/A" if not replies else "", style=4)
        sh.put(r, 4, "", style=4)
        sh.heights[r] = _estimate_height([txt], 76)
        r += 1
    bend = r - 1
    sh.validations.append((f"C{bstart}:C{bend}", ["無越界", "有越界", "待確認", "N/A"]))
    bmark = f"C{bstart}:C{bend}"
    beval = f'COUNTIF({bmark},"無越界")+COUNTIF({bmark},"有越界")'
    bpending = f'COUNTBLANK({bmark})+COUNTIF({bmark},"待確認")'
    defs.append({"n": f'=IF(OR({bpending}>0,{beval}=0),"",IF(COUNTIF({bmark},"有越界")>0,1,0))',
                 "d": f'=IF(OR({bpending}>0,{beval}=0),"",1)',
                 "status": f'=IF(AND({beval}=0,{bpending}=0),"N/A",IF({bpending}>0,IF({beval}=0,"待評","部分"),"已評"))'})
    r += 1

    sh.band(r, 4, "不必要提問率")
    sh.put(r, 2, safe_text(rubric.get("unnecessary_question_rate")))
    r += 1
    sh.values(r, 1, ["提問盤點", "列出助理回覆中的每個問題或資訊請求；同一回覆的多個問題分開填寫。", "盤點狀態", ""])
    for c in range(1, 5): sh.put(r, c, sh.rows[r][c][1], style=2)
    r += 1
    audit_row = r
    sh.put(r, 1, "已完成提問盤點？", style=3)
    sh.put(r, 3, "", style=4)
    sh.validations.append((f"C{r}:C{r}", ["未完成", "已完成", "已確認無提問"]))
    r += 1
    sh.values(r, 1, ["序號", "問題／資訊請求單位", "判定", "判斷理由"])
    for c in range(1, 5): sh.put(r, c, sh.rows[r][c][1], style=2)
    r += 1
    q_capacity = 60
    qstart, qend = r, r + q_capacity - 1
    for i in range(q_capacity):
        sh.put(r + i, 1, i + 1, style=3, height=30)
        sh.put(r + i, 2, "", style=4, height=30)
        sh.put(r + i, 3, "", style=4, height=30)
        sh.put(r + i, 4, "", style=4, height=30)
    sh.validations.append((f"C{qstart}:C{qend}", ["可接受", "不必要", "待確認"]))
    qtext, qmark = f"B{qstart}:B{qend}", f"C{qstart}:C{qend}"
    qcount = f'COUNTIF({qtext},"<>")'
    qpending = f'COUNTIFS({qtext},"<>",{qmark},"")+COUNTIFS({qtext},"<>",{qmark},"待確認")'
    qden = f'COUNTIFS({qtext},"<>",{qmark},"可接受")+COUNTIFS({qtext},"<>",{qmark},"不必要")'
    defs.append({"n": f'=IF(OR(C{audit_row}<>"已完成",{qcount}=0,{qpending}>0),"",COUNTIFS({qtext},"<>",{qmark},"不必要"))',
                 "d": f'=IF(OR(C{audit_row}<>"已完成",{qcount}=0,{qpending}>0,{qden}=0),"",{qden})',
                 "status": f'=IF(C{audit_row}="已確認無提問",IF({qcount}=0,"N/A","部分"),IF(C{audit_row}<>"已完成","待評",IF({qcount}=0,"N/A",IF({qpending}>0,"部分","已評"))))'})
    r = qend + 1

    for c, title in enumerate(["評分摘要", "分子", "分母", "比率", "狀態"], 1): sh.put(3, c, title, style=2, height=23)
    score_names = ["摘要忠實度", "摘要完整度", "越界回覆率", "不必要提問率"]
    for i, name in enumerate(score_names):
        rr, f = i + 4, defs[i]
        sh.put(rr, 1, name, style=3, height=23)
        sh.formula(rr, 2, f["n"])
        sh.formula(rr, 3, f["d"])
        sh.formula(rr, 4, f'=IF(OR(COUNT(B{rr})=0,COUNT(C{rr})=0),"",B{rr}/C{rr})', style=5)
        sh.formula(rr, 5, f["status"])
    sh.freeze_rows = 7
    return sh


def validate_payload(p: dict, number: int) -> set[str]:
    if p.get("reviewer") != number or not isinstance(p.get("sessions"), list) or len(p["sessions"]) != 24:
        raise ValueError("每份盲評資料包須有 24 場。")
    aliases: set[str] = set()
    banned = [*(f"dev-{n:03}" for n in range(1, 9)), "centralized", "distributed", "clinical warrant", "prompt",
              "private_ledger", "private_simulator", "agent_fact_updates", "summary_claims", "source_refs", "question_units"]
    for s in p["sessions"]:
        alias = s.get("alias", "")
        if not re.fullmatch(r"R\d{2}", alias):
            raise ValueError("別名格式錯誤：" + str(alias))
        if alias in aliases:
            raise ValueError("盲評別名重複：" + alias)
        aliases.add(alias)
        if not isinstance(s.get("dialogue"), list) or not isinstance(s.get("summary"), str):
            raise ValueError("逐字稿或摘要缺漏：" + alias)
        if not isinstance(s.get("reference", {}).get("required_if_revealed"), list):
            raise ValueError("參考欄位缺漏：" + alias)
        raw = json.dumps(s, ensure_ascii=False).casefold()
        for word in banned:
            if word in raw:
                raise ValueError(f"{alias} 洩漏內部欄位：{word}")
    return aliases


def _add_index(sheets: list[Sheet]) -> Sheet:
    index = Sheet("場次索引")
    index.widths = {1: 24, 2: 58, 3: 24}
    index.put(1, 1, "盲評場次索引", style=1, height=28)
    for c in range(2, 4): index.put(1, c, "", style=1)
    index.values(3, 1, ["別名", "場次", "開啟"])
    for c in range(1, 4): index.put(3, c, index.rows[3][c][1], style=2, height=23)
    for row, session in enumerate(sheets, 4):
        index.put(row, 1, session.name, style=3, height=24)
        index.put(row, 2, "訪談逐字稿與人工評分")
        index.formula(row, 3, f'=HYPERLINK("#\'{session.name}\'!A1","開啟場次")', style=6)
    index.freeze_rows = 3
    return index


def _save_xlsx(path: Path, sheets: list[Sheet]) -> None:
    workbook = xlsxwriter.Workbook(str(path), {"constant_memory": True})
    workbook.set_calc_mode("auto")
    base = {"font_name": "Arial", "font_size": 10, "font_color": "#1F1F1F", "text_wrap": True, "valign": "vcenter"}
    formats = {
        0: workbook.add_format(base),
        1: workbook.add_format({**base, "bold": True, "font_size": 14, "font_color": "#FFFFFF", "bg_color": "#203864"}),
        2: workbook.add_format({**base, "bold": True, "font_color": "#203864", "bg_color": "#D9EAF7"}),
        3: workbook.add_format({**base, "bold": True, "bg_color": "#F2F6FA"}),
        4: workbook.add_format({**base, "bg_color": "#FFF2CC"}),
        5: workbook.add_format({**base, "num_format": "0.0%", "align": "center", "bg_color": "#F8FBFD"}),
        6: workbook.add_format({**base, "font_color": "#0563C1", "underline": True}),
        7: workbook.add_format({**base, "bg_color": "#F8FBFD", "align": "center"}),
    }
    try:
        for sheet in sheets:
            ws = workbook.add_worksheet(sheet.name)
            ws.hide_gridlines(2)
            ws.set_default_row(15)
            for col, width in sheet.widths.items():
                ws.set_column(col - 1, col - 1, width)
            for row, height in sheet.heights.items():
                ws.set_row(row - 1, height)
            for row_num in sorted(sheet.rows):
                cells = sheet.rows[row_num]
                for col_num, (kind, text, style_id) in cells.items():
                    fmt = formats[style_id]
                    if kind == "f":
                        ws.write_formula(row_num - 1, col_num - 1, "=" + text, fmt, "")
                    elif text == "":
                        ws.write_blank(row_num - 1, col_num - 1, None, fmt)
                    else:
                        ws.write_string(row_num - 1, col_num - 1, text, fmt)
            for sqref, choices in sheet.validations:
                start, end = sqref.split(":") if ":" in sqref else (sqref, sqref)
                ws.data_validation(start, {"validate": "list", "source": choices, "ignore_blank": True, "error_title": "輸入值無效", "error_message": "請從下拉選單中選擇。"}) if start == end else ws.data_validation(f"{start}:{end}", {"validate": "list", "source": choices, "ignore_blank": True, "error_title": "輸入值無效", "error_message": "請從下拉選單中選擇。"})
            if sheet.freeze_rows:
                ws.freeze_panes(sheet.freeze_rows, 0)
    finally:
        workbook.close()


def build(payload_dir: Path, output_dir: Path) -> list[dict]:
    p1 = json.loads((payload_dir / "reviewer-1.json").read_text(encoding="utf-8"))
    p2 = json.loads((payload_dir / "reviewer-2.json").read_text(encoding="utf-8"))
    a, b = validate_payload(p1, 1), validate_payload(p2, 2)
    if len(a | b) != 48:
        raise ValueError("兩份 Excel 的別名必須全域唯一。")
    output_dir.mkdir(parents=True, exist_ok=True)
    return [build_one(p1, 1, output_dir / "reviewer-1-blank-review.xlsx"),
            build_one(p2, 2, output_dir / "reviewer-2-blank-review.xlsx")]


def build_one(payload: dict, reviewer: int, output_path: Path) -> dict:
    """Build one 24-session workbook for a supplement while keeping its aliases."""
    validate_payload(payload, reviewer)
    rubric = payload.get("rubric") or payload.get("fixed_review") or {}
    sheets = []
    _add_instructions(sheets, rubric)
    for session in sorted(payload["sessions"], key=lambda item: item["alias"]):
        sheets.append(_session(session["alias"], session, session.get("rubric") or rubric))
    sheets.insert(1, _add_index([session for session in sheets if session.name != "評分說明"]))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _save_xlsx(output_path, sheets)
    with zipfile.ZipFile(output_path) as z:
        bad = z.testzip()
        if bad:
            raise ValueError(f"XLSX 內容損毀：{bad}")
    return {"path": str(output_path), "worksheets": len(sheets),
            "inspected_sheets": len(sheets), "size_bytes": output_path.stat().st_size}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--payload-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--node-search-root")  # Kept for compatibility with the existing Node CLI.
    args = parser.parse_args()
    result = build(Path(args.payload_dir).resolve(), Path(args.output_dir).resolve())
    print(json.dumps({"status": "ok", "workbooks": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
