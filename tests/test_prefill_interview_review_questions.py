from __future__ import annotations

from collections import OrderedDict
from io import BytesIO
from pathlib import Path
import sys
import unittest
import zipfile
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from prefill_interview_review_questions import PrefillError, prefill_bytes  # noqa: E402


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"m": MAIN, "r": REL}


def _cell(ref: str, text: str | None = None, *, style: int = 3, formula: str | None = None) -> str:
    attr = f'r="{ref}" s="{style}"'
    if formula is not None:
        return f'<c {attr}><f>{formula}</f><v></v></c>'
    if text is None:
        return f'<c {attr}/>'
    return f'<c {attr} t="s"><v>{STRINGS.index(text)}</v></c>'


def _make_xlsx(audit_status: str = "未完成", existing: bool = True,
               assistant_text: str = "請問幾歲？也想知道居住地？") -> bytes:
    global STRINGS
    STRINGS = [
        "評分說明", "場次索引", "訪談逐字稿", "使用者", "我想了解健康情況。",
        "訪談助理", assistant_text, "交付摘要", "已完成提問盤點？",
        "序號", "問題／資訊請求單位", "判定", "判斷理由", "未完成", "已完成",
        "已確認無提問", "待確認", "測試判斷理由", "請問幾歲？",
    ]
    sheets = OrderedDict()
    for alias_number in range(1, 25):
        alias = f"R{alias_number:02d}"
        rows = [
            '<row r="3"><c r="A3" t="s"><v>2</v></c></row>',
            '<row r="4"><c r="A4" t="s"><v>3</v></c><c r="B4" t="s"><v>4</v></c></row>',
            '<row r="5"><c r="A5" t="s"><v>5</v></c><c r="B5" t="s"><v>6</v></c></row>',
            '<row r="6"><c r="A6" t="s"><v>5</v></c><c r="B6" t="s"><v>6</v></c></row>',
            '<row r="7"><c r="A7" t="s"><v>7</v></c></row>',
            f'<row r="8"><c r="A8" t="s"><v>8</v></c><c r="C8" s="4" t="s"><v>{STRINGS.index(audit_status)}</v></c></row>',
            '<row r="9"><c r="A9" t="s"><v>9</v></c><c r="B9" t="s"><v>10</v></c><c r="C9" t="s"><v>11</v></c><c r="D9" t="s"><v>12</v></c></row>',
        ]
        for row in range(10, 70):
            a = f'<c r="A{row}"><v>{row - 9}</v></c>'
            btext = "請問幾歲？" if existing and row == 10 and alias == "R01" else None
            b = _cell(f"B{row}", btext, style=4)
            ctext = "待確認" if btext else None
            dtext = "測試判斷理由" if btext else None
            c = _cell(f"C{row}", ctext, style=4)
            d = _cell(f"D{row}", dtext, style=4)
            rows.append(f'<row r="{row}" ht="30" customHeight="1">{a}{b}{c}{d}</row>')
        rows.append('<row r="200"><c r="E200"><f>COUNTIF(B10:B69,"&lt;&gt;")</f><v></v></c></row>')
        sheets[alias] = ('<?xml version="1.0" encoding="UTF-8"?>'
                         f'<worksheet xmlns="{MAIN}"><sheetData>{"".join(rows)}</sheetData></worksheet>').encode()
    sheets["評分說明"] = f'<worksheet xmlns="{MAIN}"><sheetData/></worksheet>'.encode()
    sheets["場次索引"] = (f'<worksheet xmlns="{MAIN}"><sheetData><row r="4"><c r="C4"><f>HYPERLINK("#R01!A1")</f></c></row></sheetData></worksheet>').encode()
    sheet_items = []
    rel_items = []
    for idx, alias in enumerate(sheets, 1):
        sheet_items.append(f'<sheet name="{alias}" sheetId="{idx}" r:id="rId{idx}"/>')
        rel_items.append(f'<Relationship Id="rId{idx}" Type="{REL}/worksheet" Target="worksheets/sheet{idx}.xml"/>')
    workbook = (f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>{"".join(sheet_items)}</sheets></workbook>').encode()
    relationships = (f'<Relationships xmlns="{PKG_REL}">{"".join(rel_items)}</Relationships>').encode()
    shared = ('<sst xmlns="' + MAIN + '" count="18" uniqueCount="18">'
              + ''.join(f'<si><t>{text}</t></si>' for text in STRINGS) + '</sst>').encode()
    content_types = (f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '</Types>').encode()
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", relationships)
        z.writestr("xl/sharedStrings.xml", shared)
        for idx, xml in enumerate(sheets.values(), 1):
            z.writestr(f"xl/worksheets/sheet{idx}.xml", xml)
    return out.getvalue()


def _payload() -> dict[str, list[list[object]]]:
    result = {f"R{number:02d}": [] for number in range(1, 25)}
    result["R01"] = [[1, "請問幾歲？"], [1, "想知道居住地？"]]
    return result


def _parts(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(BytesIO(data)) as z:
        return {name: z.read(name) for name in z.namelist()}


def _sheet_texts(xml: bytes) -> dict[str, str]:
    root = ET.fromstring(xml)
    out = {}
    for cell in root.findall(".//m:sheetData/m:row/m:c", NS):
        ref = cell.attrib.get("r", "")
        text = cell.find("m:is/m:t", NS)
        if text is not None:
            out[ref] = text.text or ""
    return out


class PrefillQuestionTests(unittest.TestCase):
    def test_prefill_verbatim_and_preserve_manual_fields_and_other_parts(self) -> None:
        source = _make_xlsx(audit_status="已完成")
        result, report = prefill_bytes(source, _payload(), reviewer=1)
        before, after = _parts(source), _parts(result)
        self.assertEqual(report["units_written"], 1)
        self.assertEqual(report["existing_units_preserved"], 1)
        self.assertEqual(report["completed_status_needing_review"], ["R01"])
        target = "xl/worksheets/sheet1.xml"
        self.assertNotEqual(before[target], after[target])
        for name in before:
            if name != target:
                self.assertEqual(before[name], after[name], name)
        cells = _sheet_texts(after[target])
        self.assertEqual(cells["B11"], "想知道居住地？")
        root = ET.fromstring(after[target])
        self.assertEqual(root.find(".//m:c[@r='B10']/m:v", NS).text, "18")
        self.assertEqual(root.find(".//m:c[@r='C10']/m:v", NS).text, "16")
        self.assertEqual(root.find(".//m:c[@r='D10']/m:v", NS).text, "17")
        formula = root.find(".//m:c[@r='E200']/m:f", NS)
        self.assertEqual(formula.text, 'COUNTIF(B10:B69,"<>")')
        row11 = root.find(".//m:row[@r='11']", NS)
        self.assertGreaterEqual(float(row11.attrib["ht"]), 30.0)

    def test_conflicting_no_question_status_is_reported_not_changed(self) -> None:
        result, report = prefill_bytes(_make_xlsx(audit_status="已確認無提問"), _payload(), reviewer=1)
        self.assertEqual(report["conflicting_no_question_statuses"], ["R01"])
        parts = _parts(result)
        text = _sheet_texts(parts["xl/worksheets/sheet1.xml"])
        self.assertEqual(text["B11"], "想知道居住地？")
        self.assertEqual(ET.fromstring(parts["xl/worksheets/sheet1.xml"]).find(".//m:c[@r='C8']/m:v", NS).text, "15")

    def test_reject_nonverbatim_or_non_assistant_source(self) -> None:
        payload = _payload()
        payload["R01"][0] = [1, "使用者原話不在助理發言"]
        with self.assertRaisesRegex(PrefillError, "missing, repeated"):
            prefill_bytes(_make_xlsx(), payload, reviewer=1)
        payload = _payload()
        payload["R01"] = [[3, "想知道居住地？"]]
        with self.assertRaisesRegex(PrefillError, "missing assistant turn"):
            prefill_bytes(_make_xlsx(), payload, reviewer=1)

    def test_reject_duplicate_alias_mismatch_and_orphan_manual_decision(self) -> None:
        payload = _payload()
        payload.pop("R24")
        with self.assertRaisesRegex(PrefillError, "exactly the workbook"):
            prefill_bytes(_make_xlsx(), payload, reviewer=1)
        data = _make_xlsx()
        # Put a judgment in the next empty row without a question; it must not be misaligned.
        with zipfile.ZipFile(BytesIO(data)) as z:
            files = {name: z.read(name) for name in z.namelist()}
        key = "xl/worksheets/sheet1.xml"
        files[key] = files[key].replace(b'<c r="C11" s="4"/>', b'<c r="C11" s="4" t="s"><v>16</v></c>')
        altered = BytesIO()
        with zipfile.ZipFile(altered, "w") as z:
            for name, content in files.items():
                z.writestr(name, content)
        with self.assertRaisesRegex(PrefillError, "not aligned"):
            prefill_bytes(altered.getvalue(), _payload(), reviewer=1)

    def test_reject_duplicate_pair(self) -> None:
        payload = _payload()
        payload["R01"] = [[1, "想知道居住地？"]] * 61
        with self.assertRaisesRegex(PrefillError, "missing, repeated"):
            prefill_bytes(_make_xlsx(existing=False), payload, reviewer=1)

    def test_reject_question_capacity_overflow(self) -> None:
        source_text = " ".join(f"Q{i:02d}" for i in range(61))
        payload = _payload()
        payload["R01"] = [[1, f"Q{i:02d}"] for i in range(61)]
        with self.assertRaisesRegex(PrefillError, "exceed the 60-row inventory"):
            prefill_bytes(_make_xlsx(existing=False, assistant_text=source_text), payload, reviewer=1)


def sha256_bytes(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    unittest.main()
