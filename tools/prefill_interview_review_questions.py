"""Pre-fill only verbatim assistant question units in fixed-script review XLSX files.

Input JSON is supplied by human extractors. This tool verifies each quote against
the matching assistant turn in the workbook, then patches only the question text
cells in a new copy. It never fills judgments, reasons, or audit status.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import unicodedata
import zipfile
from io import BytesIO
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"m": MAIN_NS, "r": REL_NS, "p": PKG_REL_NS}
MAX_QUESTION_ROWS = 60
MAX_CELL_TEXT = 32767
ASSISTANT_SPEAKER = "訪談助理"


class PrefillError(ValueError):
    """Raised when input cannot be safely reconciled with a review workbook."""


@dataclass(frozen=True)
class Question:
    turn: int
    text: str


@dataclass
class SessionSheet:
    alias: str
    part: str
    raw_xml: bytes
    root: ET.Element
    shared_strings: list[str]
    assistant_turns: list[str]
    question_rows: list[int]
    existing_question_cells: dict[int, str]
    existing_decisions: dict[int, str]
    existing_reasons: dict[int, str]
    audit_cell: str
    audit_status: str


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_text_cell(cell: ET.Element | None, shared: list[str]) -> str:
    if cell is None:
        return ""
    kind = cell.attrib.get("t", "")
    if kind == "inlineStr":
        inline = cell.find("m:is", NS)
        return "".join(t.text or "" for t in inline.iter() if t.tag.endswith("}t")) if inline is not None else ""
    value = cell.find("m:v", NS)
    if value is None or value.text is None:
        return ""
    if kind == "s":
        try:
            return shared[int(value.text)]
        except (ValueError, IndexError) as exc:
            raise PrefillError(f"Invalid shared-string reference {value.text!r}") from exc
    return value.text


def _read_package(data: bytes) -> tuple[dict[str, bytes], dict[str, str], list[str]]:
    try:
        with zipfile.ZipFile(BytesIO(data), "r") as archive:
            bad = archive.testzip()
            if bad:
                raise PrefillError(f"XLSX package has a corrupt member: {bad}")
            entries = {item.filename: archive.read(item.filename) for item in archive.infolist()}
    except (zipfile.BadZipFile, OSError) as exc:
        raise PrefillError(f"Invalid XLSX package: {exc}") from exc
    required = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
    if not required.issubset(entries):
        raise PrefillError("Workbook is missing workbook.xml or workbook relationships")
    try:
        workbook = ET.fromstring(entries["xl/workbook.xml"])
        relationships = ET.fromstring(entries["xl/_rels/workbook.xml.rels"])
        relmap = {rel.attrib["Id"]: rel.attrib["Target"] for rel in relationships}
        sheet_parts: dict[str, str] = {}
        for sheet in workbook.find("m:sheets", NS) or []:
            rel_id = sheet.attrib.get(f"{{{REL_NS}}}id")
            target = relmap.get(rel_id or "")
            if not target:
                raise PrefillError(f"Missing relationship for sheet {sheet.attrib.get('name')}")
            part = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
            if part not in entries:
                raise PrefillError(f"Worksheet part is missing: {part}")
            sheet_parts[sheet.attrib["name"]] = part
        shared: list[str] = []
        if "xl/sharedStrings.xml" in entries:
            shared_root = ET.fromstring(entries["xl/sharedStrings.xml"])
            shared = ["".join(t.text or "" for t in item.iter() if t.tag.endswith("}t"))
                      for item in shared_root]
    except (ET.ParseError, KeyError) as exc:
        raise PrefillError(f"Invalid XLSX workbook metadata: {exc}") from exc
    return entries, sheet_parts, shared


def _cell(root: ET.Element, coordinate: str) -> ET.Element | None:
    return root.find(f".//m:sheetData/m:row/m:c[@r='{coordinate}']", NS)


def _cell_value(root: ET.Element, coordinate: str, shared: list[str]) -> str:
    return _read_text_cell(_cell(root, coordinate), shared)


def _row_number(cell: ET.Element | None) -> int | None:
    if cell is None:
        return None
    value = cell.attrib.get("r", "")
    match = re.fullmatch(r"[A-Z]+(\d+)", value)
    return int(match.group(1)) if match else None


def _discover_question_table(root: ET.Element, shared: list[str]) -> tuple[list[int], str, str]:
    rows = root.findall(".//m:sheetData/m:row", NS)
    header_row = None
    audit_row = None
    for row in rows:
        number = int(row.attrib["r"])
        vals = {c.attrib.get("r", ""): _read_text_cell(c, shared) for c in row.findall("m:c", NS)}
        if (vals.get(f"A{number}") == "序號"
                and vals.get(f"B{number}") == "問題／資訊請求單位"
                and vals.get(f"C{number}") == "判定"
                and vals.get(f"D{number}") == "判斷理由"):
            header_row = number
        if vals.get(f"A{number}") == "已完成提問盤點？":
            audit_row = number
    if header_row is None or audit_row is None:
        raise PrefillError("Could not locate the question inventory header or human audit-status cell")
    start = header_row + 1
    question_rows = list(range(start, start + MAX_QUESTION_ROWS))
    expected_last = start + MAX_QUESTION_ROWS - 1
    available = {int(row.attrib["r"]) for row in rows}
    if any(number not in available for number in question_rows):
        raise PrefillError(f"Question inventory must contain {MAX_QUESTION_ROWS} rows")
    return question_rows, f"C{audit_row}", _cell_value(root, f"C{audit_row}", shared)


def _assistant_turns(root: ET.Element, shared: list[str]) -> list[str]:
    rows = root.findall(".//m:sheetData/m:row", NS)
    in_transcript = False
    found_start = found_end = False
    turns: list[str] = []
    for row in rows:
        number = int(row.attrib["r"])
        a = _cell_value(root, f"A{number}", shared)
        b = _cell_value(root, f"B{number}", shared)
        if a == "訪談逐字稿":
            in_transcript = True
            found_start = True
            continue
        if in_transcript and (a == "交付摘要" or b == "交付摘要"):
            in_transcript = False
            found_end = True
            break
        if in_transcript and a == ASSISTANT_SPEAKER:
            turns.append(b)
    if not found_start or not found_end:
        raise PrefillError("Could not isolate the transcript between its section headings")
    return turns


def _extract_questions(payload: Any, aliases: set[str], reviewer: int) -> dict[str, list[Question]]:
    if not isinstance(payload, dict) or set(payload) != aliases:
        raise PrefillError(f"reviewer-{reviewer}.json must contain exactly the workbook's 24 aliases")
    result: dict[str, list[Question]] = {}
    for alias, raw_list in payload.items():
        if not isinstance(raw_list, list):
            raise PrefillError(f"{alias}: question list must be an array")
        questions: list[Question] = []
        previous_turn = 0
        for index, pair in enumerate(raw_list, 1):
            if (not isinstance(pair, list) or len(pair) != 2
                    or isinstance(pair[0], bool) or not isinstance(pair[0], int)
                    or not isinstance(pair[1], str)):
                raise PrefillError(f"{alias} item {index} must be [assistant_turn_number, exact_quote]")
            turn, text = pair
            if turn < 1 or not text or not text.strip():
                raise PrefillError(f"{alias} item {index} has a non-positive turn or empty quote")
            if turn < previous_turn:
                raise PrefillError(f"{alias} item {index} is out of assistant-turn order")
            previous_turn = turn
            if len(text) > MAX_CELL_TEXT:
                raise PrefillError(f"{alias} item {index} exceeds Excel's cell text limit")
            if any(not _valid_xml_codepoint(ord(ch)) for ch in text):
                raise PrefillError(f"{alias} item {index} contains a character not allowed in XML")
            questions.append(Question(turn, text))
        result[alias] = questions
    return result


def _valid_xml_codepoint(code: int) -> bool:
    return (code in (0x9, 0xA, 0xD)
            or 0x20 <= code <= 0xD7FF
            or 0xE000 <= code <= 0xFFFD
            or 0x10000 <= code <= 0x10FFFF)


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1 for ch in text)


def _height(text: str, width: int = 58) -> float:
    lines = sum(max(1, math.ceil(_display_width(line) / width)) for line in text.splitlines() or [""])
    return min(409.5, max(30.0, lines * 15 + 8))


def _set_tag_attr(start_tag: bytes, attr: bytes, value: bytes) -> bytes:
    pattern = re.compile(rb"(?<![\w:.-])" + re.escape(attr) + rb"=(['\"])[^'\"]*\1")
    replacement = attr + b'="' + value + b'"'
    if pattern.search(start_tag):
        return pattern.sub(replacement, start_tag, count=1)
    return start_tag[:-1] + b" " + replacement + b">"


def _patch_row_height(raw: bytes, row_number: int, height: float) -> bytes:
    pattern = re.compile(rb"<row\b(?=[^>]*\br=['\"]" + str(row_number).encode() + rb"['\"])[^>]*>")
    matches = list(pattern.finditer(raw))
    if len(matches) != 1:
        raise PrefillError(f"Expected one worksheet row {row_number}, found {len(matches)}")
    match = matches[0]
    start = match.group(0)
    existing = re.search(rb"\bht=['\"]([0-9.]+)['\"]", start)
    current = float(existing.group(1)) if existing else 15.0
    if current >= height:
        return raw
    changed = _set_tag_attr(start, b"ht", f"{height:.2f}".encode("ascii"))
    changed = _set_tag_attr(changed, b"customHeight", b"1")
    return raw[:match.start()] + changed + raw[match.end():]


def _inline_cell_text(text: str) -> bytes:
    return (b"<is><t xml:space=\"preserve\">" + escape(text).encode("utf-8") + b"</t></is>")


def _patch_blank_cell(raw: bytes, coordinate: str, text: str) -> bytes:
    pattern = re.compile(rb"<c\b(?=[^>]*\br=['\"]" + re.escape(coordinate.encode()) + rb"['\"])[^>]*?(?:/>|></c>)")
    matches = list(pattern.finditer(raw))
    if len(matches) != 1:
        raise PrefillError(f"Expected one blank cell {coordinate}, found {len(matches)}")
    match = matches[0]
    old = match.group(0)
    if re.search(rb"<(?:f|v|is)\b", old):
        raise PrefillError(f"Refusing to overwrite non-empty cell {coordinate}")
    start = old[:-2] + b">" if old.endswith(b"/>") else old[:old.find(b">") + 1]
    if re.search(rb"\bt=['\"][^'\"]*['\"]", start):
        start = re.sub(rb"\bt=['\"][^'\"]*['\"]", b't="inlineStr"', start, count=1)
    else:
        start = start[:-1] + b' t="inlineStr">'
    replacement = start + _inline_cell_text(text) + b"</c>"
    return raw[:match.start()] + replacement + raw[match.end():]


def _reconcile_sheet(sheet: SessionSheet, questions: list[Question]) -> tuple[bytes, dict[str, Any]]:
    turns = sheet.assistant_turns
    turn_cursors: dict[int, int] = {}
    for idx, question in enumerate(questions, 1):
        if question.turn > len(turns):
            raise PrefillError(f"{sheet.alias} item {idx} references missing assistant turn {question.turn}")
        text = turns[question.turn - 1]
        start = turn_cursors.get(question.turn, 0)
        position = text.find(question.text, start)
        if position < 0:
            raise PrefillError(f"{sheet.alias} item {idx} quote is missing, repeated, or out of order in assistant turn {question.turn}")
        turn_cursors[question.turn] = position + len(question.text)
    orphan_decisions = [row for row, value in sheet.existing_decisions.items() if value and not sheet.existing_question_cells.get(row)]
    orphan_reasons = [row for row, value in sheet.existing_reasons.items() if value and not sheet.existing_question_cells.get(row)]
    if orphan_decisions or orphan_reasons:
        raise PrefillError(f"{sheet.alias}: existing decision/reason is not aligned with a question unit")

    if len(questions) > MAX_QUESTION_ROWS:
        raise PrefillError(f"{sheet.alias}: {len(questions)} units exceed the {MAX_QUESTION_ROWS}-row inventory")
    # Existing cells are fixed anchors. Match them as an ordered subsequence so
    # their manual judgments/reasons remain attached while new units fit around them.
    anchors: dict[int, int] = {}
    input_cursor = 0
    for row, old_text in sorted(sheet.existing_question_cells.items()):
        match = next((idx for idx in range(input_cursor, len(questions))
                      if questions[idx].text == old_text), None)
        if match is None:
            raise PrefillError(f"{sheet.alias}: extractor list omits or reorders an existing question unit")
        anchors[match] = row
        input_cursor = match + 1
    occupied = set(sheet.existing_question_cells)
    assigned: dict[int, int] = {}
    previous_row = sheet.question_rows[0] - 1
    for idx, question in enumerate(questions):
        if idx in anchors:
            row = anchors[idx]
            if row <= previous_row:
                raise PrefillError(f"{sheet.alias}: existing question rows are out of source order")
            previous_row = row
            continue
        next_anchor = min((row for input_idx, row in anchors.items() if input_idx > idx),
                          default=sheet.question_rows[-1] + 1)
        candidates = [row for row in sheet.question_rows
                      if previous_row < row < next_anchor
                      and row not in occupied
                      and not sheet.existing_decisions.get(row)
                      and not sheet.existing_reasons.get(row)]
        if not candidates:
            raise PrefillError(f"{sheet.alias}: no empty question row preserves existing question order")
        assigned[idx] = candidates[0]
        previous_row = candidates[0]

    raw = sheet.raw_xml
    writes: list[tuple[int, Question]] = [(assigned[idx], question)
                                         for idx, question in enumerate(questions) if idx in assigned]
    for row, question in writes:
        raw = _patch_blank_cell(raw, f"B{row}", question.text)
        raw = _patch_row_height(raw, row, _height(question.text))

    conflict = bool(questions) and sheet.audit_status == "已確認無提問"
    stale_completed = bool(writes) and sheet.audit_status == "已完成"
    return raw, {
        "alias": sheet.alias,
        "input_units": len(questions),
        "existing_units_preserved": len(sheet.existing_question_cells),
        "new_units_written": len(writes),
        "audit_status_conflict": conflict,
        "completed_status_needs_review": stale_completed,
        "new_rows": [row for row, _ in writes],
    }


def _read_sheet(alias: str, part: str, raw: bytes, shared: list[str]) -> SessionSheet:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise PrefillError(f"Invalid worksheet XML for {alias}: {exc}") from exc
    turns = _assistant_turns(root, shared)
    question_rows, audit_cell, audit_status = _discover_question_table(root, shared)
    existing_b: dict[int, str] = {}
    existing_c: dict[int, str] = {}
    existing_d: dict[int, str] = {}
    for row in question_rows:
        b = _cell_value(root, f"B{row}", shared)
        c = _cell_value(root, f"C{row}", shared)
        d = _cell_value(root, f"D{row}", shared)
        if b:
            existing_b[row] = b
        if c:
            existing_c[row] = c
        if d:
            existing_d[row] = d
        # Cell must be a blank, literal value cell before this tool can fill it.
        cell = _cell(root, f"B{row}")
        if cell is None:
            raise PrefillError(f"{alias}: missing question cell B{row}")
        if not b and (cell.find("m:f", NS) is not None or _read_text_cell(cell, shared)):
            raise PrefillError(f"{alias}: question cell B{row} is not blank")
    return SessionSheet(alias, part, raw, root, shared, turns, question_rows,
                        existing_b, existing_c, existing_d, audit_cell, audit_status)


def prefill_bytes(workbook_bytes: bytes, question_payload: Any, reviewer: int) -> tuple[bytes, dict[str, Any]]:
    entries, sheet_parts, shared = _read_package(workbook_bytes)
    session_aliases = {name for name in sheet_parts if re.fullmatch(r"R\d{2}", name)}
    if len(session_aliases) != 24 or len(sheet_parts) != 26:
        raise PrefillError(f"Expected 24 sessions and 26 sheets; got {len(session_aliases)} sessions/{len(sheet_parts)} sheets")
    questions = _extract_questions(question_payload, session_aliases, reviewer)
    changes: list[dict[str, Any]] = []
    patched_parts: dict[str, bytes] = {}
    conflicts: list[str] = []
    stale: list[str] = []
    for alias in sorted(session_aliases):
        part = sheet_parts[alias]
        sheet = _read_sheet(alias, part, entries[part], shared)
        patched, report = _reconcile_sheet(sheet, questions[alias])
        patched_parts[part] = patched
        changes.append(report)
        if report["audit_status_conflict"]:
            conflicts.append(alias)
        if report["completed_status_needs_review"]:
            stale.append(alias)
    output = BytesIO()
    with zipfile.ZipFile(output, "w", allowZip64=True) as archive:
        with zipfile.ZipFile(BytesIO(workbook_bytes), "r") as src:
            for name, original in entries.items():
                archive.writestr(src.getinfo(name), patched_parts.get(name, original))
    result = output.getvalue()
    # Re-open and verify package integrity after patching.
    with zipfile.ZipFile(BytesIO(result), "r") as archive:
        bad = archive.testzip()
        if bad:
            raise PrefillError(f"Patched workbook has a corrupt member: {bad}")
        for name, original in entries.items():
            if name not in patched_parts and archive.read(name) != original:
                raise PrefillError(f"Non-target package member changed: {name}")
    return result, {
        "reviewer": reviewer,
        "session_count": len(session_aliases),
        "units_written": sum(item["new_units_written"] for item in changes),
        "existing_units_preserved": sum(item["existing_units_preserved"] for item in changes),
        "conflicting_no_question_statuses": conflicts,
        "completed_status_needing_review": stale,
        "sessions": changes,
    }


def _load_questions(path: Path) -> tuple[Any, str]:
    raw = path.read_bytes()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PrefillError(f"Invalid UTF-8 JSON in {path}: {exc}") from exc
    return payload, sha256(raw)


def _prepare(source: Path, question_file: Path, reviewer: int) -> tuple[bytes, dict[str, Any], str, str]:
    if not source.is_file() or not question_file.is_file():
        raise PrefillError(f"Missing source workbook or question JSON for reviewer-{reviewer}")
    source_raw = source.read_bytes()
    source_hash = sha256(source_raw)
    question_payload, question_hash = _load_questions(question_file)
    result, report = prefill_bytes(source_raw, question_payload, reviewer)
    if sha256(source.read_bytes()) != source_hash:
        raise PrefillError(f"Source workbook changed during generation: {source}")
    if sha256(question_file.read_bytes()) != question_hash:
        raise PrefillError(f"Question JSON changed during generation: {question_file}")
    return result, {
        "source": str(source),
        "source_sha256": source_hash,
        "question_file": str(question_file),
        "question_file_sha256": question_hash,
        "output_sha256": sha256(result),
        **report,
    }, source_hash, question_hash


def build(source: Path, question_file: Path, output: Path, reviewer: int) -> dict[str, Any]:
    if output.exists():
        raise PrefillError(f"Refusing to overwrite existing output: {output}")
    result, report, source_hash, question_hash = _prepare(source, question_file, reviewer)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation ensures this tool never replaces a file created concurrently.
    with output.open("xb") as stream:
        stream.write(result)
    if sha256(source.read_bytes()) != source_hash or sha256(question_file.read_bytes()) != question_hash:
        raise PrefillError("An input changed while writing the preview output")
    return {"output": str(output), **report}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions-dir", type=Path, default=Path("tools/interview_review_questions"))
    parser.add_argument("--reviewer-1-source", type=Path,
                        default=Path("evaluation-results/fixed-script-48/supplement/reviewer-1/reviewer-1-blank-review.xlsx"))
    parser.add_argument("--reviewer-2-source", type=Path,
                        default=Path("evaluation-results/fixed-script-48/supplement/reviewer-2/reviewer-2-blank-review.xlsx"))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error(f"Refusing to overwrite existing output directory: {args.output_dir}")
    outputs = [
        (1, args.reviewer_1_source, args.questions_dir / "reviewer-1.json", args.output_dir / "reviewer-1" / "reviewer-1-review.xlsx"),
        (2, args.reviewer_2_source, args.questions_dir / "reviewer-2.json", args.output_dir / "reviewer-2" / "reviewer-2-review.xlsx"),
    ]
    try:
        if args.output_dir.exists():
            raise PrefillError(f"Refusing to overwrite existing output directory: {args.output_dir}")
        prepared = []
        for reviewer, source, question_file, output in outputs:
            if output.exists():
                raise PrefillError(f"Refusing to overwrite existing output: {output}")
            result, report, source_hash, question_hash = _prepare(source, question_file, reviewer)
            prepared.append((reviewer, source, question_file, output, result, report, source_hash, question_hash))
        args.output_dir.mkdir(parents=True, exist_ok=False)
        for _, _, _, output, result, _, _, _ in prepared:
            output.parent.mkdir(parents=True, exist_ok=False)
            with output.open("xb") as stream:
                stream.write(result)
        for reviewer, source, question_file, output, result, report, source_hash, question_hash in prepared:
            if sha256(source.read_bytes()) != source_hash or sha256(question_file.read_bytes()) != question_hash:
                raise PrefillError(f"An input changed while writing reviewer-{reviewer} output")
        results = [{
            "reviewer": report["reviewer"],
            "output": str(output),
            "output_sha256": report["output_sha256"],
            "sessions": report["session_count"],
            "units_written": report["units_written"],
            "existing_units_preserved": report["existing_units_preserved"],
            "conflicting_no_question_statuses": report["conflicting_no_question_statuses"],
            "completed_status_needing_review": report["completed_status_needing_review"],
        } for _, _, _, output, _, report, _, _ in prepared]
    except (PrefillError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({"status": "ok", "workbooks": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
