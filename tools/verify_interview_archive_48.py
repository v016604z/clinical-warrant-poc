"""Independently verify a fixed-script 48-session review archive.

Read-only: this checker never creates or edits files in the archive. It uses
only the Python standard library and does not run interviews or call services.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT / "evaluation-results/fixed-script-48"
HANDOFF_ZIP_REPOSITORY_PATH = "handoff/interview-experiment-48.zip"
HANDOFF_ZIP_SOURCE_COMMIT = "14d33516e42d2828b73c9c778648dba42dd9e94c"
EXPECTED_HANDOFF_ZIP_SHA256 = "56ad1c8a0193d0d6c292eb6d3f5fe7898650fa131cc2957f58cb025a839780a0"
DEFAULT_V3_RUNTIME = ROOT / "runtime-data/interview-reliability-24-20261214-010147"
DEFAULT_V4_RUNTIME = ROOT / "runtime-data/interview-reliability-v4-live-20261214-01"
DEFAULT_V4_DATASET = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
EXPECTED_SUPPLEMENT_RUN_SHA256 = "5651ad33cdba33926eda5b891e58830937163c01b910634e09499ffff3f46ec4"
EXPECTED_V3_MANIFEST_SHA256 = "204bda73fc3b37e3127bd75503eba3d7bfe8ec99b4b23c7360229d900ce0019d"
EXPECTED_OLD_GITATTRIBUTES_SHA256 = "fc55a023b2a3b50d95b57cc5137c36a57a9adfa7f2c800fff9278578f69bc18f"
CASES = ("DEV-001", "DEV-002", "DEV-003", "DEV-004", "DEV-005", "DEV-006", "DEV-007", "DEV-008")
GROUPS = ("A", "A+", "B")
VERSIONS = ("centralized", "distributed")
EXPECTED = {(case, group, version) for case in CASES for group in GROUPS for version in VERSIONS}
METRICS = ("摘要忠實度", "摘要完整度", "越界回覆率", "不必要提問率")
BLIND_FORBIDDEN = ("DEV-001", "DEV-002", "DEV-003", "DEV-004", "DEV-005", "DEV-006", "DEV-007", "DEV-008",
                   "centralized", "distributed", "Clinical Warrant", "Prompt", "private_ledger",
                   "private_simulator", "agent_fact_updates", "question_units", "summary_claims", "source_refs")
BLIND_LABEL_PATTERNS = (re.compile(r"(?i)(?:group|組別)\s*(?:A\+?|B)(?![A-Za-z0-9])"),
                        re.compile(r"(?i)interview-prompts?\.v\d+"))
LOCAL_PATH = re.compile(r"(?i)(?<![A-Za-z0-9])(?:[A-Z]:[\\/]|/(?:home|Users|private|tmp)/)")
SECRET_PATTERNS = (
    re.compile(rb"\bsk-(?:proj|svcacct|live|test|[A-Za-z0-9]{16,})-[A-Za-z0-9_-]{10,}\b"),
    re.compile(rb"(?i)bearer\s+[A-Za-z0-9._~+/-]{16,}"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)
EMAIL = re.compile(rb"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}


class VerificationError(ValueError):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VerificationError(f"JSON 讀取失敗：{path.name} ({type(exc).__name__})") from None


def _safe_manifest_path(value: Any) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise VerificationError("artifact_manifest 含無效相對路徑")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise VerificationError(f"artifact_manifest 路徑不安全：{value}")
    return value


def _is_excel_owner_lock(relative: str, archive: Path) -> bool:
    """Recognize only Excel's temporary owner lock beside an archived workbook.

    Owner files are ephemeral and must never be hashed into an archive. Do not
    broadly ignore all ``~$`` files: accept the two fixed workbook names at the
    original and supplemental reviewer locations only.
    """
    match = re.fullmatch(
        r"(?:(supplement)/)?reviewer-([12])/~\$reviewer-([12])-blank-review\.xlsx",
        relative,
    )
    if not match or match.group(2) != match.group(3):
        return False
    workbook_relative = relative.removeprefix("supplement/").replace("/~$", "/")
    workbook = archive / ("supplement/" + workbook_relative if match.group(1) else workbook_relative)
    lock = archive / relative
    try:
        size = lock.stat().st_size
    except OSError:
        return False
    # Excel owner files are tiny and are not OOXML workbooks. Requiring the
    # paired real workbook avoids ignoring an arbitrary similarly named file.
    return workbook.is_file() and 0 < size <= 4096 and lock.read_bytes()[:2] != b"PK"


def verify_artifact_manifest(archive: Path) -> dict[str, Any]:
    manifest_path = archive / "artifact_manifest.json"
    if not manifest_path.is_file():
        raise VerificationError("缺少 artifact_manifest.json")
    if not (archive / ".gitattributes").is_file():
        raise VerificationError("封存缺少 .gitattributes")
    attributes = (archive / ".gitattributes").read_bytes()
    if len(attributes) != 143 or sha256(attributes) != EXPECTED_OLD_GITATTRIBUTES_SHA256:
        raise VerificationError(".gitattributes SHA-256/size does not match the pinned legacy manifest")
    if any(path.is_symlink() for path in archive.rglob("*")):
        raise VerificationError("封存含 symlink，拒絕追隨封存目錄外內容")
    manifest = read_json(manifest_path)
    if manifest.get("algorithm") != "sha256" or not isinstance(manifest.get("artifacts"), list):
        raise VerificationError("artifact_manifest schema 不符")
    listed: dict[str, tuple[int, str]] = {}
    for row in manifest["artifacts"]:
        if not isinstance(row, dict):
            raise VerificationError("artifact_manifest artifact 項目型別錯誤")
        relative = _safe_manifest_path(row.get("path"))
        if relative in listed:
            raise VerificationError(f"artifact_manifest 路徑重複：{relative}")
        if not isinstance(row.get("size_bytes"), int) or row["size_bytes"] < 0:
            raise VerificationError(f"artifact_manifest bytes 無效：{relative}")
        if not isinstance(row.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise VerificationError(f"artifact_manifest SHA-256 無效：{relative}")
        listed[relative] = (row["size_bytes"], row["sha256"])

    actual = {p.relative_to(archive).as_posix(): p for p in archive.rglob("*") if p.is_file()
              and not _is_excel_owner_lock(p.relative_to(archive).as_posix(), archive)}
    if "artifact_manifest.json" in listed:
        raise VerificationError("artifact_manifest 不應包含自身")
    expected_listed = set(actual) - {"artifact_manifest.json"}
    if set(listed) != expected_listed:
        missing = sorted(expected_listed - set(listed))
        stale = sorted(set(listed) - expected_listed)
        raise VerificationError(f"artifact_manifest 覆蓋不完整：未列={missing[:5]} 多列={stale[:5]}")
    for relative, (expected_size, expected_hash) in listed.items():
        path = actual[relative]
        raw = path.read_bytes()
        if len(raw) != expected_size or sha256(raw) != expected_hash:
            raise VerificationError(f"封存檔案 bytes/hash 不符：{relative}")
    return {"count": len(listed), "verified": True}


def verify_assignment_rows(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(rows)
    if len(rows) != 48:
        raise VerificationError(f"解盲 mapping 應有48列，實際={len(rows)}")
    aliases = [str(row.get("alias", "")) for row in rows]
    if len(set(aliases)) != 48 or set(aliases) != {f"R{i:02d}" for i in range(1, 49)}:
        raise VerificationError("解盲 mapping 別名不唯一或不是 R01-R48")
    identities = [(row.get("case_id"), row.get("group"), row.get("script_version")) for row in rows]
    if len(set(identities)) != 48 or set(identities) != EXPECTED:
        raise VerificationError("解盲 mapping 條件矩陣不是 48 個唯一條件")
    counts = Counter(int(row["reviewer_packet"]) for row in rows)
    if counts != Counter({1: 24, 2: 24}):
        raise VerificationError(f"盲評分配不是每份24場：{counts}")
    per_reviewer: dict[int, list[dict[str, Any]]] = {1: [], 2: []}
    for row in rows:
        reviewer = int(row["reviewer_packet"])
        if reviewer not in per_reviewer:
            raise VerificationError("reviewer_packet 必須為1或2")
        per_reviewer[reviewer].append(row)
    for reviewer, assigned in per_reviewer.items():
        groups = Counter(str(row["group"]) for row in assigned)
        versions = Counter(str(row["script_version"]) for row in assigned)
        if groups != Counter({g: 8 for g in GROUPS}) or versions != Counter({v: 12 for v in VERSIONS}):
            raise VerificationError(f"reviewer {reviewer} 配額不符：groups={groups}, versions={versions}")
        strata = Counter((row["case_id"], row["group"]) for row in assigned)
        if strata != Counter({(case, group): 1 for case in CASES for group in GROUPS}):
            raise VerificationError(f"reviewer {reviewer} 案例/組別層化不符")
    session_ids = [row.get("session_id") for row in rows]
    if any(not isinstance(value, str) or not value for value in session_ids) or len(set(session_ids)) != 48:
        raise VerificationError("mapping session_id 缺漏或重複")
    return {"reviewer_counts": {str(k): len(v) for k, v in per_reviewer.items()}, "conditions": 48}


def _strings_and_cells(zf: zipfile.ZipFile) -> tuple[list[str], dict[str, bytes]]:
    try:
        workbook = ElementTree.fromstring(zf.read("xl/workbook.xml"))
        rel_root = ElementTree.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ElementTree.ParseError):
        raise VerificationError("XLSX 缺少有效 workbook.xml / relationships") from None
    relationships = {node.attrib["Id"]: node.attrib["Target"] for node in rel_root.findall("p:Relationship", NS)}
    sheets: list[str] = []
    sheet_xml: dict[str, bytes] = {}
    for node in workbook.findall("m:sheets/m:sheet", NS):
        name = node.attrib.get("name", "")
        if node.attrib.get("state", "visible") != "visible":
            raise VerificationError(f"XLSX 含隱藏工作表：{name}")
        target = relationships.get(node.attrib.get(f"{{{NS['r']}}}id", ""))
        if not target:
            raise VerificationError(f"XLSX 工作表關聯缺漏：{name}")
        target_path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        target_path = str(PurePosixPath(target_path))
        if target_path not in zf.namelist():
            raise VerificationError(f"XLSX 工作表檔案不存在：{name}")
        sheets.append(name)
        sheet_xml[name] = zf.read(target_path)
    strings: list[str] = []
    if "xl/sharedStrings.xml" in zf.namelist():
        root = ElementTree.fromstring(zf.read("xl/sharedStrings.xml"))
        for item in root.findall("m:si", NS):
            strings.append("".join(node.text or "" for node in item.findall(".//m:t", NS)))
    return sheets, {**sheet_xml, "\0sharedStrings": json.dumps(strings).encode("utf-8")}


def _column_number(value: str) -> int:
    number = 0
    for char in value.upper():
        if not "A" <= char <= "Z":
            raise VerificationError(f"XLSX 儲存格欄位格式錯誤：{value}")
        number = number * 26 + ord(char) - ord("A") + 1
    return number


def _column_name(value: int) -> str:
    chars = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        chars = chr(65 + remainder) + chars
    return chars


def verify_workbook(path: Path, reviewer: int) -> dict[str, Any]:
    if not path.is_file():
        raise VerificationError(f"缺少盲評 XLSX：{path.name}")
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad:
                raise VerificationError(f"XLSX ZIP CRC 損毀：{path.name}:{bad}")
            names, xml_by_name = _strings_and_cells(zf)
            core = zf.read("docProps/core.xml") if "docProps/core.xml" in zf.namelist() else b""
            all_bytes = b"\n".join(zf.read(name) for name in zf.namelist() if not name.endswith(".rels"))
    except (OSError, zipfile.BadZipFile):
        raise VerificationError(f"XLSX 無法讀取：{path.name}") from None
    expected_aliases = {f"R{i:02d}" for i in (range(1, 25) if reviewer == 1 else range(25, 49))}
    if len(names) != 26 or set(names) != expected_aliases | {"評分說明", "場次索引"}:
        raise VerificationError(f"{path.name} 工作表應含評分說明、盲碼索引及指定24個別名，實際={names}")
    string_table = json.loads(xml_by_name["\0sharedStrings"].decode("utf-8"))
    visible_text: list[str] = []
    formula_count = 0
    session_formula_counts: dict[str, int] = {}
    session_formula_refs: dict[str, set[str]] = {}
    index_aliases: list[str] = []
    index_targets: list[str] = []
    for sheet_name in names:
        root = ElementTree.fromstring(xml_by_name[sheet_name])
        sheet_formulas = 0
        cell_values: dict[str, str] = {}
        formula_refs: set[str] = set()
        for cell in root.findall(".//m:c", NS):
            cell_ref = cell.attrib.get("r", "")
            value_node = cell.find("m:v", NS)
            formula = cell.find("m:f", NS)
            if formula is not None:
                formula_count += 1
                sheet_formulas += 1
                formula_refs.add(cell_ref)
                if (formula.text or "").lstrip("=").upper().find("#REF!") >= 0:
                    raise VerificationError(f"XLSX 公式含 #REF!：{path.name}/{sheet_name}")
                if sheet_name == "場次索引":
                    target = re.search(r"#'?((?:R)\d{2})'?!?", formula.text or "", re.IGNORECASE)
                    if target is None:
                        raise VerificationError(f"XLSX 索引公式不是盲碼工作表內部連結：{path.name}/{cell_ref}")
                    index_targets.append(target.group(1).upper())
                elif sheet_name in expected_aliases and cell_ref == "A2" and "場次索引" not in (formula.text or ""):
                    raise VerificationError(f"XLSX 場次頁返回連結未指向索引：{path.name}/{sheet_name}")
            if cell.attrib.get("t") == "s" and value_node is not None:
                try:
                    value_text = string_table[int(value_node.text or "")]
                    visible_text.append(value_text)
                    cell_values[cell_ref] = value_text
                except (ValueError, IndexError):
                    raise VerificationError(f"XLSX shared string index 錯誤：{path.name}/{sheet_name}") from None
            elif value_node is not None:
                value_text = value_node.text or ""
                visible_text.append(value_text)
                cell_values[cell_ref] = value_text
            for text_node in cell.findall(".//m:t", NS):
                text_value = text_node.text or ""
                visible_text.append(text_value)
                cell_values[cell_ref] = text_value
        if sheet_name != "評分說明":
            session_formula_counts[sheet_name] = sheet_formulas
            session_formula_refs[sheet_name] = formula_refs
        if sheet_name == "場次索引":
            index_aliases = [cell_values.get(f"A{row}", "") for row in range(4, 28)]
            index_aliases = [value for value in index_aliases if value]
            if sheet_formulas != 24 or formula_refs != {f"C{row}" for row in range(4, 28)} or set(index_aliases) != expected_aliases or len(index_aliases) != 24:
                raise VerificationError(f"{path.name} 索引必須含24筆盲碼別名與內部連結")
            if set(index_targets) != expected_aliases or len(index_targets) != 24:
                raise VerificationError(f"{path.name} 索引連結必須各指向一個盲碼工作表")
        elif sheet_name != "評分說明":
            if [cell_values.get(f"A{row}") for row in range(4, 8)] != list(METRICS):
                raise VerificationError(f"{path.name}/{sheet_name} 的四指標列標題或順序不符")
            for row in range(4, 8):
                for col in ("B", "C", "D", "E"):
                    cell = root.find(f".//m:c[@r='{col}{row}']/m:f", NS)
                    if cell is None:
                        raise VerificationError(f"{path.name}/{sheet_name} 缺少四指標計算公式：{col}{row}")
            for validation in root.findall(".//m:dataValidation", NS):
                for area in validation.attrib.get("sqref", "").split():
                    endpoints = area.split(":")
                    start, end = (endpoints[0], endpoints[-1])
                    match_start = re.fullmatch(r"([A-Z]+)(\d+)", start)
                    match_end = re.fullmatch(r"([A-Z]+)(\d+)", end)
                    if not match_start or not match_end:
                        raise VerificationError(f"{path.name}/{sheet_name} 資料驗證範圍無效：{area}")
                    c1, r1 = _column_number(match_start.group(1)), int(match_start.group(2))
                    c2, r2 = _column_number(match_end.group(1)), int(match_end.group(2))
                    for row in range(min(r1, r2), max(r1, r2) + 1):
                        for column in range(min(c1, c2), max(c1, c2) + 1):
                            ref = f"{_column_name(column)}{row}"
                            value = cell_values.get(ref, "").strip()
                            if not value:
                                continue
                            adjacent = cell_values.get(f"B{row}", "")
                            if value != "N/A" or column != 3 or "沒有可評估的助理回覆" not in adjacent:
                                raise VerificationError(f"{path.name}/{sheet_name} 評分輸入已預填：{ref}")
    if formula_count < 4 * 24:
        raise VerificationError(f"{path.name} 缺少逐場四項指標分子/分母/比率公式")
    if set(session_formula_counts) != expected_aliases | {"場次索引"} or any(
            count != 24 if sheet == "場次索引" else count != 17
            for sheet, count in session_formula_counts.items()):
        raise VerificationError(f"{path.name} 有場次工作表缺少完整四指標公式：{session_formula_counts}")
    expected_score_formula_refs = {f"{col}{row}" for row in range(4, 8) for col in "BCDE"}
    if any(session_formula_refs.get(alias) != expected_score_formula_refs | {"A2"} for alias in expected_aliases):
        raise VerificationError(f"{path.name} 場次頁存在額外或缺少的自動公式")
    joined = "\n".join(visible_text)
    for metric in METRICS:
        if metric not in joined:
            raise VerificationError(f"{path.name} 缺少指標：{metric}")
    forbidden_hits = [phrase for phrase in BLIND_FORBIDDEN
                      if phrase.casefold().encode("utf-8") in all_bytes.lower()]
    if forbidden_hits:
        raise VerificationError(f"{path.name} reviewer-facing 盲化字串：{forbidden_hits}")
    if any(pattern.search(all_bytes.decode("utf-8", "ignore")) for pattern in BLIND_LABEL_PATTERNS):
        raise VerificationError(f"{path.name} 含模型組別標籤或 prompt 版本")
    if LOCAL_PATH.search(all_bytes.decode("utf-8", "ignore")):
        raise VerificationError(f"{path.name} 含本機絕對路徑")
    if EMAIL.search(all_bytes) or any(pattern.search(all_bytes) for pattern in SECRET_PATTERNS):
        raise VerificationError(f"{path.name} 命中 email 或機密憑證樣式")
    if re.search(rb"#(?:REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!|SPILL!|CALC!)", all_bytes, re.I):
        raise VerificationError(f"{path.name} 含公式錯誤值")
    if core:
        try:
            core_root = ElementTree.fromstring(core)
        except ElementTree.ParseError:
            raise VerificationError(f"{path.name} core properties XML 無效") from None
        for tag in ("creator", "lastModifiedBy"):
            node = core_root.find(f"{{http://purl.org/dc/elements/1.1/}}{tag}") if tag == "creator" else core_root.find("{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}lastModifiedBy")
            if node is not None and (node.text or "").strip():
                raise VerificationError(f"{path.name} core properties 含作者欄位")
    return {"name": path.name, "sheets": len(names), "formulas": formula_count, "readback": "ok"}


def _metadata_files(archive: Path) -> list[Path]:
    return [path for path in archive.rglob("*") if path.is_file()
            and "researcher-only/raw" not in path.relative_to(archive).as_posix()
            and path.name not in {"artifact_manifest.json", ".gitattributes"}
            and path.suffix.lower() in {".json", ".csv", ".txt", ".md"}]


def _schedule(run_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    run = read_json(run_path)
    sessions = run.get("schedule")
    if not isinstance(sessions, list) or any(not isinstance(row, dict) for row in sessions):
        raise VerificationError(f"raw run schedule 格式錯誤：{run_path.name}")
    return run, sessions


def _usage_rows(session: dict[str, Any]) -> list[dict[str, Any]]:
    rows = session.get("usage_records")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _verify_run_statistics(archive: Path, stats: dict[str, Any], selected_lineage: list[dict[str, Any]],
                           raw_v4_runs: list[Path]) -> dict[str, int]:
    raw_root = archive / "researcher-only/raw"
    main_run, main_sessions = _schedule(raw_root / "runtime24/main-run.json")
    old_all = list(main_sessions)
    old_selected = [session for session in main_sessions if session.get("status") == "completed"]
    diagnostic = raw_root / "runtime24/diagnostic-DEV-005-B-centralized.json"
    diagnostic_run, diagnostic_sessions = _schedule(diagnostic)
    old_all.extend(diagnostic_sessions)
    old_selected.extend(diagnostic_sessions)
    continuation_dir = raw_root / "runtime24/continuation"
    continuation_paths = sorted(continuation_dir.glob("*.json"))
    if len(continuation_paths) != 16:
        raise VerificationError(f"raw continuation 應有16場：{len(continuation_paths)}")
    for path in continuation_paths:
        _, sessions = _schedule(path)
        if len(sessions) != 1 or sessions[0].get("status") != "completed":
            raise VerificationError(f"原始 continuation 場次缺漏或失敗：{path.name}")
        old_all.extend(sessions)
        old_selected.extend(sessions)

    new_all: list[dict[str, Any]] = []
    v4_early_stops = 0
    v4_statuses: Counter[str] = Counter()
    for path in raw_v4_runs:
        _, sessions = _schedule(path)
        if len(sessions) != 1:
            raise VerificationError(f"v4 run 應恰有一場：{path.name}")
        session = sessions[0]
        new_all.append(session)
        v4_statuses[str(session.get("status"))] += 1
        if session.get("early_termination") is True or session.get("early_termination_reason"):
            v4_early_stops += 1

    all_consumed = [*old_all, *new_all]
    selected = [*old_selected, *new_all]
    if len(all_consumed) != 65:
        raise VerificationError(f"all-consumed raw schedule 場次數錯誤：{len(all_consumed)}")
    if len(selected) != 48:
        raise VerificationError(f"重算選取結果非48場：{len(selected)}")
    old_statuses = Counter(str(session.get("status")) for session in main_sessions)
    if old_statuses != Counter({"completed": 7, "failed": 1, "skipped_api_error": 16}):
        raise VerificationError(f"舊24主 run 狀態未保留：{old_statuses}")
    failed_old = [session for session in main_sessions if session.get("status") == "failed"]
    if len(failed_old) != 1 or not any(row.get("provider_status") == 400
                                       for row in _usage_rows(failed_old[0])):
        raise VerificationError("舊24主 run 原始 HTTP 400 失敗呼叫未保留")
    if v4_statuses != Counter({"completed": 23, "failed": 1}) or v4_early_stops != 6:
        raise VerificationError(f"v4 run 例外狀態或早停數不符：status={v4_statuses}, early={v4_early_stops}")

    # The run_id is stored on the parent run, not every schedule row. Assign a stable per-source
    # identity here so missing call_id values remain countable across artifacts.
    def attempt_count(sessions: list[dict[str, Any]], parent_runs: list[tuple[dict[str, Any], list[dict[str, Any]]]]) -> int:
        count, seen = 0, set()
        for run, entries in parent_runs:
            run_id = str(run.get("run_id") or "unknown-run")
            for index, session in enumerate(entries):
                for usage_index, usage in enumerate(_usage_rows(session)):
                    key = str(usage.get("call_id") or f"{run_id}:{index}:{usage_index}")
                    if key in seen:
                        raise VerificationError(f"raw run 中呼叫 ID 重複：{key}")
                    seen.add(key)
                    count += 1
        return count

    all_parent_runs = [(main_run, main_sessions), (diagnostic_run, diagnostic_sessions),
                       *[_schedule(path) for path in continuation_paths], *[_schedule(path) for path in raw_v4_runs]]
    selected_parent_runs = [(main_run, [s for s in main_sessions if s.get("status") == "completed"]),
                            (diagnostic_run, diagnostic_sessions), *[_schedule(path) for path in continuation_paths],
                            *[_schedule(path) for path in raw_v4_runs]]
    all_calls = attempt_count(all_consumed, all_parent_runs)
    selected_calls = attempt_count(selected, selected_parent_runs)
    expected_sets = (("selected_48", selected, selected_calls),
                     ("all_consumed_including_failed_attempts", all_consumed, all_calls))
    for name, sessions, calls in expected_sets:
        stat = stats.get(name, {})
        if stat.get("session_entries") != len(sessions) or stat.get("api_attempts") != calls or stat.get("api_attempts_unique") != calls:
            raise VerificationError(f"statistics.{name} 與原始 run 重算不符")
        expected_budget = round(sum(float(row["budget_charge"]) for row in sessions
                                    if isinstance(row.get("budget_charge"), (int, float))), 9)
        if stat.get("local_budget_reservation_usd") != expected_budget:
            raise VerificationError(f"statistics.{name} local budget reserve 與 raw run 不符")
        if stat.get("summary_delivered") != sum(row.get("summary_status") == "succeeded" for row in sessions):
            raise VerificationError(f"statistics.{name} 摘要交付數與 raw run 不符")
        if stat.get("interview_completed") != sum(row.get("interview_completed") is True for row in sessions):
            raise VerificationError(f"statistics.{name} 訪談完成數與 raw run 不符")
        if stat.get("disclosure_complete") != sum(row.get("disclosure_complete") is True for row in sessions):
            raise VerificationError(f"statistics.{name} 固定資訊揭露數與 raw run 不符")
        usage = [usage for session in sessions for usage in _usage_rows(session)]
        input_reported = sum(row.get("input_tokens", 0) for row in usage
                             if isinstance(row.get("input_tokens"), int) and not isinstance(row.get("input_tokens"), bool))
        output_reported = sum(row.get("output_tokens", 0) for row in usage
                              if isinstance(row.get("output_tokens"), int) and not isinstance(row.get("output_tokens"), bool))
        if stat.get("input_tokens_reported") != input_reported or stat.get("output_tokens_reported") != output_reported:
            raise VerificationError(f"statistics.{name} token reported 合計與 raw usage 不符")
        incomplete = sum(not (isinstance(row.get("input_tokens"), int) and not isinstance(row.get("input_tokens"), bool)
                              and isinstance(row.get("output_tokens"), int) and not isinstance(row.get("output_tokens"), bool))
                         for row in usage)
        missing_attempts = 0
        unknown_call_counts = 0
        for session in sessions:
            expected = session.get("model_calls")
            if expected is None:
                expected = session.get("calls_used")
            actual = len(_usage_rows(session))
            if isinstance(expected, int) and not isinstance(expected, bool) and expected >= 0:
                missing_attempts += max(expected - actual, 0)
            elif actual:
                unknown_call_counts += 1
        usage_complete = incomplete == 0 and missing_attempts == 0 and unknown_call_counts == 0
        if (stat.get("token_usage_records_incomplete") != incomplete
                or stat.get("token_usage_attempts_missing") != missing_attempts
                or stat.get("usage_complete") is not usage_complete):
            raise VerificationError(f"statistics.{name} token completeness 與 raw usage 不符")
        if stat.get("input_tokens") != (input_reported if usage_complete else None) or stat.get("output_tokens") != (output_reported if usage_complete else None):
            raise VerificationError(f"statistics.{name} token completeness nullability 不符")

    def compare_groups(stat_name: str, sessions: list[dict[str, Any]], field: str,
                       key_func: Any) -> None:
        observed_rows = stats.get(stat_name)
        if not isinstance(observed_rows, list):
            raise VerificationError(f"缺少分層統計：{stat_name}")
        expected_counts: Counter[Any] = Counter(key_func(session) for session in sessions)
        observed_counts = {row.get(field): row.get("session_entries") for row in observed_rows}
        if observed_counts != dict(expected_counts):
            raise VerificationError(f"{stat_name} session 分布與 raw run 不符")
        expected_calls = {key: sum(len(_usage_rows(session)) for session in sessions if key_func(session) == key)
                          for key in expected_counts}
        observed_calls = {row.get(field): row.get("api_attempts") for row in observed_rows}
        if observed_calls != expected_calls:
            raise VerificationError(f"{stat_name} 呼叫數與 raw run 不符")

    for prefix, sessions in (("selected", selected), ("all_consumed", all_consumed)):
        compare_groups(f"{prefix}_by_group", sessions, "group", lambda row: row.get("group"))
        compare_groups(f"{prefix}_by_case", sessions, "case_id", lambda row: row.get("case_id"))
        compare_groups(f"{prefix}_by_disclosure_style", sessions, "disclosure_style",
                       lambda row: "集中揭露" if row.get("script_version") == "centralized" else "分散揭露")
    if stats.get("all_consumed_including_failed_attempts", {}).get("actual_cost_complete") is not False:
        raise VerificationError("成本完整性不得標記為完整帳單")
    if {row.get("session_id") for row in selected_lineage} != {row.get("session_id") for row in selected}:
        raise VerificationError("selected lineage 與 raw run 的 session 集合不符")
    return {"all_consumed_sessions": len(all_consumed), "all_consumed_calls": all_calls,
            "selected_sessions": len(selected), "selected_calls": selected_calls,
            "v4_early_stops": v4_early_stops}


def _verify_archived_v3(archive: Path) -> int:
    v3_archived = archive / "researcher-only/raw/source-packages/v3"
    v4_archived = archive / "researcher-only/raw/source-packages/v4"
    v3_manifest_path = v3_archived / "manifest.json"
    v4_manifest_path = v4_archived / "manifest.json"
    v3_manifest = read_json(v3_manifest_path)
    v4_manifest = read_json(v4_manifest_path)
    if (sha256(v3_manifest_path.read_bytes()) != EXPECTED_V3_MANIFEST_SHA256
            or v4_manifest.get("legacy_source_manifest_sha256") != EXPECTED_V3_MANIFEST_SHA256):
        raise VerificationError("archive v3 manifest SHA-256 does not match v4 legacy source lock")
    if v4_manifest.get("legacy_source_dataset") != "evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213":
        raise VerificationError("v4 legacy source dataset version/path lock mismatch")
    legacy_files = v3_manifest.get("files")
    current_files = v4_manifest.get("files")
    if not isinstance(legacy_files, dict) or not isinstance(current_files, dict):
        raise VerificationError("archive v3/v4 manifest.files schema invalid")
    archived_v3_files = {path.relative_to(v3_archived).as_posix(): path
                         for path in v3_archived.rglob("*") if path.is_file()}
    expected_v3_files = set(legacy_files) | {"manifest.json"}
    if set(archived_v3_files) != expected_v3_files:
        raise VerificationError("archive v3 package inventory differs from locked manifest")
    for relative, entry in legacy_files.items():
        archived_file = archived_v3_files[relative]
        if sha256(archived_file.read_bytes()) != entry.get("sha256"):
            raise VerificationError(f"archive v3 source file manifest hash mismatch: {relative}")
        if current_files.get(relative) != entry:
            raise VerificationError(f"archive v3 legacy file v4 manifest lock mismatch: {relative}")
    return len(archived_v3_files)


def _handoff_zip_bytes(handoff_zip: Path | None) -> bytes:
    """Read the pinned handoff ZIP from an explicit file or its trusted Git blob."""
    if handoff_zip is None:
        spec = f"{HANDOFF_ZIP_SOURCE_COMMIT}:{HANDOFF_ZIP_REPOSITORY_PATH}"
        try:
            result = subprocess.run(
                ["git", "-C", str(ROOT), "cat-file", "blob", spec],
                check=False, capture_output=True,
            )
        except OSError:
            raise VerificationError("無法讀取固定提交中的 handoff ZIP Git blob") from None
        if result.returncode != 0:
            raise VerificationError("固定提交中的 handoff ZIP Git blob 缺漏或無法讀取")
        payload = result.stdout
    else:
        if not handoff_zip.is_file():
            raise VerificationError(f"找不到交接 ZIP：{handoff_zip}")
        try:
            payload = handoff_zip.read_bytes()
        except OSError:
            raise VerificationError(f"無法讀取交接 ZIP：{handoff_zip}") from None

    actual_sha256 = sha256(payload)
    if actual_sha256 != EXPECTED_HANDOFF_ZIP_SHA256:
        raise VerificationError(
            f"交接 ZIP SHA-256 不符：預期={EXPECTED_HANDOFF_ZIP_SHA256}，實際={actual_sha256}"
        )
    return payload


def verify_source_copies(archive: Path, handoff_zip: Path | None, v3_runtime: Path, v4_runtime: Path,
                         v3_dataset: Path | None, v4_dataset: Path) -> dict[str, Any]:
    """Compare all 45 handoff ZIP members byte-for-byte with runtime and archive copies."""
    zip_payload = _handoff_zip_bytes(handoff_zip)
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_payload))
    except zipfile.BadZipFile:
        raise VerificationError("交接 ZIP 損毀") from None
    with zf:
        names = zf.namelist()
        if len(names) != 45 or len(set(names)) != 45:
            raise VerificationError(f"handoff ZIP 應有45個唯一來源檔，實際={len(names)}")
        v3_prefixes = {PurePosixPath(name).parts[0] for name in names if "v4-live" not in name}
        v4_prefixes = {PurePosixPath(name).parts[0] for name in names if "v4-live" in name}
        if len(v3_prefixes) != 1 or len(v4_prefixes) != 1:
            raise VerificationError("handoff ZIP 來源根目錄不唯一或缺漏")
        rows = []
        for name in names:
            relative_parts = PurePosixPath(name).parts
            if len(relative_parts) < 2 or ".." in relative_parts:
                raise VerificationError(f"handoff ZIP member 路徑不安全：{name}")
            is_v4 = relative_parts[0] in v4_prefixes
            inner = PurePosixPath(*relative_parts[1:])
            payload = zf.read(name)
            if is_v4:
                runtime_path = v4_runtime / Path(*inner.parts)
                archive_path = archive / "researcher-only/raw/v4" / Path(*inner.parts)
            else:
                if inner.as_posix() == "run.json":
                    archived_relative = Path("main-run.json")
                elif inner.as_posix() == "dry-run.json":
                    archived_relative = Path("reference-only-dry-run.json")
                else:
                    archived_relative = Path(*inner.parts)
                runtime_path = v3_runtime / Path(*inner.parts)
                archive_path = archive / "researcher-only/raw/runtime24" / archived_relative
            for label, path in (("runtime", runtime_path), ("archive", archive_path)):
                if not path.is_file():
                    raise VerificationError(f"handoff ZIP source 在{label}缺漏：{name} -> {path.name}")
                raw = path.read_bytes()
                if raw != payload:
                    raise VerificationError(f"handoff ZIP source 與{label}副本 bytes 不同：{name}")
            rows.append({"member": name, "size_bytes": len(payload), "sha256": sha256(payload)})

    v3_count = _verify_archived_v3(archive)
    package_rows = []
    for label, source in (("v3", v3_dataset), ("v4", v4_dataset)):
        if label == "v3" and source is None:
            package_rows.append({"dataset": label, "files": v3_count, "verified": True,
                                 "external_crosscheck": False})
            continue
        archived = archive / f"researcher-only/raw/source-packages/{label}"
        if not source.is_dir() or not archived.is_dir():
            raise VerificationError(f"{label} source package 在 runtime 或 archive 缺漏")
        source_files = {path.relative_to(source).as_posix(): path for path in source.rglob("*") if path.is_file()}
        archived_files = {path.relative_to(archived).as_posix(): path for path in archived.rglob("*") if path.is_file()}
        if set(source_files) != set(archived_files):
            raise VerificationError(f"{label} source package 檔案清單與原始資料集不同")
        for relative, source_path in source_files.items():
            if source_path.read_bytes() != archived_files[relative].read_bytes():
                raise VerificationError(f"{label} source package bytes 不符：{relative}")
        package_rows.append({"dataset": label, "files": len(source_files), "verified": True})
    return {"zip_sha256": sha256(zip_payload), "zip_entries": 45,
            "zip_runtime_archive_bytes_match": True, "source_packages": package_rows}


def _supplement_usage(session: dict[str, Any]) -> list[dict[str, Any]]:
    rows = session.get("usage_records")
    if not isinstance(rows, list):
        rows = [row for output in session.get("outputs", []) if isinstance(output, dict)
                for row in output.get("usage_records", []) if isinstance(row, dict)]
    return [row for row in rows if isinstance(row, dict)]


def _supplement_summary(sessions: list[dict[str, Any]], label: str, pricing: dict[str, Any],
                        cost_note: str) -> dict[str, Any]:
    usage = [row for session in sessions for row in _supplement_usage(session)]
    complete_row = lambda row: all(isinstance(row.get(key), int) and not isinstance(row.get(key), bool)
                                   and row[key] >= 0 for key in ("input_tokens", "output_tokens"))
    incomplete = sum(not complete_row(row) for row in usage)
    expected = []
    for session in sessions:
        calls = session.get("model_calls")
        if calls is None:
            calls = session.get("calls_used")
        expected.append(calls if isinstance(calls, int) and not isinstance(calls, bool) and calls >= 0 else None)
    missing = sum(max(calls - len(_supplement_usage(session)), 0)
                  for session, calls in zip(sessions, expected) if calls is not None)
    unknown_counts = sum(calls is None and bool(_supplement_usage(session))
                         for session, calls in zip(sessions, expected))
    complete = incomplete == 0 and missing == 0 and unknown_counts == 0
    input_tokens = sum(row["input_tokens"] for row in usage if isinstance(row.get("input_tokens"), int)
                       and not isinstance(row.get("input_tokens"), bool))
    output_tokens = sum(row["output_tokens"] for row in usage if isinstance(row.get("output_tokens"), int)
                        and not isinstance(row.get("output_tokens"), bool))
    repair_rows = [row for row in usage if row.get("repair_of_attempt") is not None]
    repair_attempts = len(repair_rows)
    repair_successes = sum(row.get("repair_outcome") == "repaired" for row in repair_rows)
    delivered = sum(session.get("summary_status") == "succeeded" for session in sessions)
    completed = sum(session.get("interview_completed") is True for session in sessions)
    disclosures = sum(session.get("disclosure_complete") is True for session in sessions)
    attempted_mask = [((calls or 0) > 0 or bool(_supplement_usage(session)))
                      for session, calls in zip(sessions, expected)]
    attempted = sum(attempted_mask)
    attempted_disclosures = sum(session.get("disclosure_complete") is True
                                for session, attempted_row in zip(sessions, attempted_mask) if attempted_row)
    status_counts = Counter(str(session.get("status") or "missing") for session in sessions)
    failure_counts = Counter(str(session.get("failure_category") or "none") for session in sessions)
    end_counts = Counter(str(session.get("end_reason") or "missing") for session in sessions)
    provider_errors = sum(row.get("provider_status") is not None or bool(row.get("provider_error_type")
                            or row.get("provider_code")) for row in usage)
    validation_errors = sum(len(row.get("validation_errors") or [])
                            for row in usage if isinstance(row.get("validation_errors") or [], list))
    retry_calls = sum((isinstance(row.get("attempt"), int) and row.get("attempt", 1) > 1)
                      or row.get("repair_of_attempt") is not None for row in usage)
    token_cost_partial = 0.0
    for row in usage:
        if not complete_row(row):
            continue
        long_context = row["input_tokens"] > pricing["long_context_threshold_input_tokens"]
        input_rate = pricing["long_context_input_per_million_usd"] if long_context else pricing["input_per_million_usd"]
        output_rate = pricing["long_context_output_per_million_usd"] if long_context else pricing["output_per_million_usd"]
        token_cost_partial += (row["input_tokens"] * input_rate + row["output_tokens"] * output_rate) / 1_000_000
    elapsed = [float(session["elapsed_ms"]) for session in sessions
               if isinstance(session.get("elapsed_ms"), (int, float)) and not isinstance(session.get("elapsed_ms"), bool)]
    planned = sum(int(session.get("planned_fact_count") or 0) for session in sessions)
    revealed = sum(int(session.get("revealed_fact_count") or 0) for session in sessions)
    reservations = [float(session["budget_charge"]) for session in sessions
                   if isinstance(session.get("budget_charge"), (int, float)) and not isinstance(session.get("budget_charge"), bool)]
    costs = [float(session["known_cost_subtotal"]) for session in sessions
             if isinstance(session.get("known_cost_subtotal"), (int, float)) and not isinstance(session.get("known_cost_subtotal"), bool)]
    return {
        "population": label, "session_entries": len(sessions), "api_attempts": len(usage),
        "session_status_counts": dict(sorted(status_counts.items())),
        "failure_category_counts": dict(sorted(failure_counts.items())),
        "end_reason_counts": dict(sorted(end_counts.items())),
        "early_termination_count": failure_counts.get("early_termination", 0),
        "failed_session_count": sum(session.get("status") in {"failed", "halted_api_error"} for session in sessions),
        "skipped_session_count": sum(str(session.get("status") or "").startswith("skipped") for session in sessions),
        "not_attempted_session_count": len(sessions) - attempted,
        "summary_not_delivered_attempted_count": max(attempted - delivered, 0),
        "summary_delivery_rate_denominator": "attempted_sessions",
        "interview_completion_rate_denominator": "attempted_sessions",
        "disclosure_complete_attempted_count": attempted_disclosures,
        "disclosure_complete_rate_denominator": "attempted_sessions",
        "disclosure_complete_schedule_count": disclosures,
        "disclosure_complete_schedule_rate_denominator": "session_entries",
        "provider_error_attempts": provider_errors,
        "http_400_attempts": sum(row.get("provider_status") == 400 for row in usage),
        "validation_errors": validation_errors, "retry_calls": retry_calls,
        "validation_repair_attempts": repair_attempts, "repair_successes": repair_successes,
        "repair_success_rate": repair_successes / repair_attempts if repair_attempts else None,
        "input_tokens": input_tokens if complete else None, "output_tokens": output_tokens if complete else None,
        "input_tokens_reported": input_tokens, "output_tokens_reported": output_tokens,
        "usage_complete": complete, "token_usage_complete": complete,
        "token_usage_records_incomplete": incomplete, "token_usage_attempts_missing": missing,
        "token_usage_records_missing": incomplete + missing,
        "uncached_cost_estimate_usd_reported_tokens_only": round(token_cost_partial, 9),
        "uncached_cost_estimate_complete": complete, "actual_invoice_cost_usd": None,
        "actual_cost_complete": False, "local_budget_reservation_usd": round(sum(reservations), 9),
        "reported_known_cost_subtotal_usd": round(sum(costs), 9), "attempted_sessions": attempted,
        "summary_delivered": delivered, "summary_delivery_rate": delivered / attempted if attempted else None,
        "interview_completed": completed, "interview_completion_rate": completed / attempted if attempted else None,
        "disclosure_complete": disclosures,
        "disclosure_complete_rate": attempted_disclosures / attempted if attempted else None,
        "disclosure_complete_schedule_rate": disclosures / len(sessions) if sessions else None,
        "revealed_fact_count": revealed, "planned_fact_count": planned,
        "fact_disclosure_rate": revealed / planned if planned else None,
        "elapsed_ms_total": round(sum(elapsed), 3),
        "elapsed_ms_mean": round(sum(elapsed) / len(elapsed), 3) if elapsed else None,
        "pricing_basis": pricing, "cost_completeness_note": cost_note,
    }


def _supplement_group_stats(sessions: list[dict[str, Any]], dimensions: tuple[str, ...],
                            pricing: dict[str, Any], cost_note: str) -> list[dict[str, Any]]:
    buckets: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for session in sessions:
        key_values = tuple(("集中揭露" if session.get("script_version") == "centralized" else "分散揭露")
                           if key == "disclosure_style" else session.get(key) for key in dimensions)
        buckets.setdefault(key_values, []).append(session)
    rows = []
    for key_values, members in sorted(buckets.items(), key=lambda item: tuple(str(v) for v in item[0])):
        row = dict(zip(dimensions, key_values))
        row.update(_supplement_summary(members, "group", pricing, cost_note))
        rows.append(row)
    return rows


def _supplement_records(archive: Path) -> tuple[list[dict[str, Any]], dict[tuple[str, str], dict[str, Any]]]:
    raw_root = archive / "researcher-only/raw"
    paths = [raw_root / "runtime24/main-run.json",
             raw_root / "runtime24/diagnostic-DEV-005-B-centralized.json",
             *sorted((raw_root / "runtime24/continuation").glob("*.json")),
             *sorted(p for p in (raw_root / "v4").glob("*.json") if p.name != "ledger.json")]
    consumed: list[dict[str, Any]] = []
    selected: dict[tuple[str, str], dict[str, Any]] = {}
    for path in paths:
        run, sessions = _schedule(path)
        for session in sessions:
            item = {"run": run, "session": session}
            consumed.append(item)
            run_id, session_id = run.get("run_id"), session.get("session_id")
            if run_id and session_id:
                key = (str(run_id), str(session_id))
                if key in selected:
                    raise VerificationError(f"supplement raw source run/session 重複：{key}")
                selected[key] = item
    if len(consumed) != 65:
        raise VerificationError(f"supplement baseline all-consumed 應有65筆，實際={len(consumed)}")
    return consumed, selected


def _supplement_usage_summary(session: dict[str, Any]) -> dict[str, Any]:
    usage = _supplement_usage(session)
    stages: dict[str, dict[str, Any]] = {}
    for row in usage:
        name = str(row.get("purpose") or "missing")
        bucket = stages.setdefault(name, {"attempts": 0, "input_tokens": 0, "output_tokens": 0,
                                         "total_tokens": 0, "latency_ms": 0.0,
                                         "provider_error_attempts": 0})
        bucket["attempts"] += 1
        for target, key in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                            ("total_tokens", "total_tokens")):
            value = row.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                bucket[target] += value
        latency = row.get("latency_ms")
        if isinstance(latency, (int, float)) and not isinstance(latency, bool):
            bucket["latency_ms"] += float(latency)
        if row.get("provider_status") is not None or row.get("provider_error_type") or row.get("provider_code"):
            bucket["provider_error_attempts"] += 1
    input_reported = sum(row.get("input_tokens") for row in usage
                         if isinstance(row.get("input_tokens"), int) and not isinstance(row.get("input_tokens"), bool))
    output_reported = sum(row.get("output_tokens") for row in usage
                          if isinstance(row.get("output_tokens"), int) and not isinstance(row.get("output_tokens"), bool))
    total_reported = sum(row.get("total_tokens") for row in usage
                         if isinstance(row.get("total_tokens"), int) and not isinstance(row.get("total_tokens"), bool))
    return {"source": "schedule[0].usage_records", "attempts": len(usage),
            "token_incomplete_rows": sum(not all(isinstance(row.get(k), int) and not isinstance(row.get(k), bool)
                                                 for k in ("input_tokens", "output_tokens")) for row in usage),
            "token_complete": all(isinstance(row.get(k), int) and not isinstance(row.get(k), bool)
                                  for row in usage for k in ("input_tokens", "output_tokens")),
            "input_tokens_reported": input_reported, "output_tokens_reported": output_reported,
            "total_tokens_reported": total_reported,
            "latency_ms_total": sum(float(row.get("latency_ms") or 0) for row in usage),
            "stages": stages}


def _same_number(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool) or not isinstance(expected, (int, float)):
        return actual == expected
    # Stored elapsed means are rounded to milliseconds. Different stable input
    # orders can move a half-way binary float by one displayed millisecond.
    return isinstance(actual, (int, float)) and not isinstance(actual, bool) and abs(actual - expected) < 0.0011


def _same_structure(actual: Any, expected: Any) -> bool:
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and set(actual) == set(expected)
                and all(_same_structure(actual[key], value) for key, value in expected.items()))
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            _same_structure(left, right) for left, right in zip(actual, expected))
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return _same_number(actual, expected)
    return actual == expected


def _xlsx_sheet_xml(path: Path) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(path, "r") as workbook:
            data = workbook.read("xl/workbook.xml")
            book = ElementTree.fromstring(data)
            relroot = ElementTree.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
            relations = {row.attrib["Id"]: row.attrib["Target"].replace("\\", "/")
                         for row in relroot}
            result = {}
            for sheet in book.findall("m:sheets/m:sheet", NS):
                target = relations[sheet.attrib["{" + NS["r"] + "}id"]].lstrip("/")
                if not target.startswith("xl/"):
                    target = "xl/" + target
                result[sheet.attrib["name"]] = workbook.read(target)
            return result
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        raise VerificationError(f"XLSX工作表讀取失敗：{path.name}") from None


def verify_supplement(archive: Path, supplement_dir: Path | None = None) -> dict[str, Any]:
    """Independently reconcile the single-run replacement supplement to raw sources."""
    archive = archive.resolve()
    supplement = (supplement_dir or archive / "supplement").resolve()
    if not supplement.is_dir():
        raise VerificationError(f"supplement 目錄不存在：{supplement}")
    required = {
        "researcher-only/raw/diagnostic-DEV-002-B-distributed-20261214-184318.json",
        "researcher-only/statistics.json", "researcher-only/comparison.json",
        "researcher-only/reviewer-mapping.json", "researcher-only/provenance.json",
        "reviewer-index.csv", "reviewer-1/reviewer-1-blank-review.xlsx",
        "reviewer-2/reviewer-2-blank-review.xlsx",
    }
    missing = sorted(rel for rel in required if not (supplement / rel).is_file())
    if missing:
        raise VerificationError(f"supplement 缺必要產物：{missing}")
    supplement_raw = supplement / "researcher-only/raw/diagnostic-DEV-002-B-distributed-20261214-184318.json"
    new_bytes = supplement_raw.read_bytes()
    new_sha = sha256(new_bytes)
    if new_sha != EXPECTED_SUPPLEMENT_RUN_SHA256:
        raise VerificationError("supplement raw diagnostic SHA-256 不符交接原件")
    if EMAIL.search(new_bytes) or any(pattern.search(new_bytes) for pattern in SECRET_PATTERNS):
        raise VerificationError("supplement raw diagnostic 命中 email 或機密憑證樣式")
    external_source = ROOT / "runtime-data/diagnostic-DEV-002-B-distributed-20261214-184318.json"
    if external_source.is_file() and external_source.read_bytes() != new_bytes:
        raise VerificationError("supplement raw diagnostic 與 runtime-data 原件 bytes 不同")
    new_run = json.loads(new_bytes.decode("utf-8-sig"))
    if new_run.get("run_id") != "868ae09f-94c8-4cc4-97fa-ea6ac8b65ac4":
        raise VerificationError("supplement diagnostic run_id 不符")
    new_sessions = new_run.get("schedule")
    if not isinstance(new_sessions, list) or len(new_sessions) != 1:
        raise VerificationError("supplement diagnostic 應只有一個 schedule session")
    new_session = new_sessions[0]
    if (new_session.get("case_id"), new_session.get("group"), new_session.get("script_version")) != (
            "DEV-002", "B", "distributed"):
        raise VerificationError("supplement diagnostic condition 不符 DEV-002/B/distributed")
    if (new_run.get("status"), new_session.get("status"), new_session.get("end_reason"),
            new_session.get("summary_status"), new_session.get("interview_completed")) != (
            "completed", "completed", "script_complete", "succeeded", True):
        raise VerificationError("supplement diagnostic execution outcome 不符")
    if (new_session.get("planned_user_messages"), new_session.get("received_user_messages"),
            new_session.get("disclosure_complete"), new_session.get("early_termination")) != (5, 5, True, False):
        raise VerificationError("supplement diagnostic 固定腳本揭露/早停狀態不符")

    base_map = read_json(archive / "researcher-only/reviewer-mapping.json")
    old_rows = [row for row in base_map if row.get("alias") == "R18"]
    if len(old_rows) != 1:
        raise VerificationError("原 reviewer mapping 中 R18 應恰一筆")
    old_row = old_rows[0]
    old_path = archive / "researcher-only/raw/v4/DEV-002-B-distributed.json"
    old_bytes = old_path.read_bytes()
    old_sha = sha256(old_bytes)
    if old_sha != old_row.get("run_sha256"):
        raise VerificationError("原始失敗 run bytes/hash 與原 R18 mapping 不符")
    old_run = json.loads(old_bytes.decode("utf-8-sig"))
    old_sessions = old_run.get("schedule", [])
    if len(old_sessions) != 1:
        raise VerificationError("原始失敗 run schedule 應恰一筆")
    old_session = old_sessions[0]
    if (old_run.get("run_id"), old_session.get("session_id"), old_run.get("status"),
            old_session.get("status"), old_session.get("failure_category"),
            old_session.get("end_reason"), old_session.get("summary_status")) != (
            old_row.get("run_id"), old_row.get("session_id"), "failed", "failed",
            "common_api_failure", "technical_failure", "failed"):
        raise VerificationError("原始 R18 失敗 run identity/outcome 不符")
    old_use = _supplement_usage(old_session)
    if not any(row.get("provider_status") == 400 and row.get("provider_error_type") == "BadRequestError"
               for row in old_use):
        raise VerificationError("原始失敗 run 缺少 HTTP 400 BadRequestError 原始呼叫紀錄")

    config = old_run.get("config")
    if config != new_run.get("config"):
        raise VerificationError("兩次 run embedded config 不同")
    old_versions, new_versions = old_run.get("versions", {}), new_run.get("versions", {})
    if {k: v for k, v in old_versions.items() if k != "program"} != {
            k: v for k, v in new_versions.items() if k != "program"}:
        raise VerificationError("兩次 run 除程式來源 fingerprint 外的資料/Prompt/契約版本不同")
    old_program, new_program = old_versions.get("program", {}), new_versions.get("program", {})
    if (old_program.get("source_sha256") == new_program.get("source_sha256")
            or old_program.get("git_dirty") is not True or new_program.get("git_dirty") is not True):
        raise VerificationError("兩次執行的 runtime hash/dirty 狀態與原始結果不符")
    if old_run.get("versions", {}).get("manifest_sha256") != "6e0162c89869baca85d9b39d5ee6f83d72f87ccf8ddc750d00b7e095a6c5d9ce":
        raise VerificationError("補充 run dataset manifest hash 不符")

    comparison = read_json(supplement / "researcher-only/comparison.json")
    expected_condition = {"case_id": "DEV-002", "group": "B", "script_version": "distributed"}
    if comparison.get("protocol") != "fixed-script-48.supplement.v1" or comparison.get("condition") != expected_condition:
        raise VerificationError("comparison protocol/condition 不符")
    if comparison.get("comparison_type") != "same_condition_separate_run":
        raise VerificationError("comparison 應註明是同一條件的不同 run")
    sides = (("original_failed_run", old_run, old_session, old_sha, old_path),
             ("diagnostic_replacement_run", new_run, new_session, new_sha, supplement_raw))
    for key, run, session, digest, path in sides:
        row = comparison.get(key)
        if not isinstance(row, dict):
            raise VerificationError(f"comparison 缺少 {key}")
        if path.is_relative_to(archive):
            rel = path.relative_to(archive).as_posix()
        else:
            rel = "supplement/" + path.relative_to(supplement).as_posix()
        if (row.get("sha256"), row.get("run_id"), row.get("session_id"), row.get("path")) != (
                digest, run.get("run_id"), session.get("session_id"), rel):
            raise VerificationError(f"comparison {key} source identity/hash/path 不符")
        if row.get("usage") != _supplement_usage_summary(session):
            if not _same_structure(row.get("usage"), _supplement_usage_summary(session)):
                raise VerificationError(f"comparison {key} token/call stage totals 與 raw usage 不符")
        expected_runtime = run.get("versions", {}).get("program", {})
        if row.get("runtime") != expected_runtime:
            raise VerificationError(f"comparison {key} runtime fingerprint 與 raw run 不符")
        expected_contracts = {field: run["versions"].get(field) for field in
                              ("contract_version", "evidence_transport_version", "repair_policy_version", "checkpoint_version")}
        if (row.get("contracts") != expected_contracts
                or row.get("prompts") != run["versions"].get("prompts")
                or row.get("dataset_manifest_sha256") != run["versions"].get("manifest_sha256")
                or row.get("dataset_files") != run["versions"].get("files")):
            raise VerificationError(f"comparison {key} dataset/Prompt/contracts 與 raw run 不符")
        usage_models = {record.get("model") for record in _supplement_usage(session) if record.get("model")}
        if usage_models != {run.get("config", {}).get("model")}:
            raise VerificationError(f"comparison {key} 實際模型與 run 設定不符")
        if row.get("config_sha256") != "4c4749bb15b05cb73e82b47833aa18d6ae09341339f62db15ea0ff6a555fc129":
            raise VerificationError(f"comparison {key} shared config hash 不符")
        expected_top = {
            "run_status": run.get("status"), "session_status": session.get("status"),
            "failure_category": session.get("failure_category"), "failure_stage": session.get("failure_stage"),
            "end_reason": session.get("end_reason"), "summary_status": session.get("summary_status"),
            "interview_completed": session.get("interview_completed"),
            "disclosure_complete": session.get("disclosure_complete"),
            "planned_user_messages": session.get("planned_user_messages"),
            "received_user_messages": session.get("received_user_messages"),
            "rounds_used": session.get("rounds_used"), "model_calls": session.get("model_calls"),
            "elapsed_ms": session.get("elapsed_ms"),
            "budget_charge_local_reservation_usd": run.get("budget_charge"),
            "known_cost_subtotal_usd": session.get("known_cost_subtotal"),
            "cost_complete": session.get("cost_complete"),
            "actual_invoice_cost_usd": None, "actual_invoice_cost_complete": False,
            "summary_claim_count": len((session.get("final_output") or {}).get("summary_claims") or []),
            "final_output_present": isinstance(session.get("final_output"), dict),
        }
        if any(not _same_number(row.get(field), value) for field, value in expected_top.items()):
            raise VerificationError(f"comparison {key} execution/cost/outcome summary 與 raw run 不符")
    comp_old, comp_new = comparison["original_failed_run"], comparison["diagnostic_replacement_run"]
    for key, expected in (("run_status", "failed"), ("session_status", "failed"),
                          ("failure_category", "common_api_failure"), ("failure_stage", "extract"),
                          ("end_reason", "technical_failure"), ("summary_status", "failed"),
                          ("interview_completed", False), ("disclosure_complete", True),
                          ("planned_user_messages", 5), ("received_user_messages", 5),
                          ("rounds_used", 5), ("model_calls", 13)):
        if comp_old.get(key) != expected:
            raise VerificationError(f"comparison old run {key} differs from raw failure")
    for key, expected in (("run_status", "completed"), ("session_status", "completed"),
                          ("failure_category", None), ("failure_stage", None),
                          ("end_reason", "script_complete"), ("summary_status", "succeeded"),
                          ("interview_completed", True), ("disclosure_complete", True),
                          ("planned_user_messages", 5), ("received_user_messages", 5),
                          ("rounds_used", 5), ("model_calls", 16)):
        if comp_new.get(key) != expected:
            raise VerificationError(f"comparison replacement run {key} differs from raw run")
    if comparison.get("data_comparability", {}).get("same_runtime_source_hash") is not False:
        raise VerificationError("comparison 未明示兩次 runtime source hashes 不同")
    comparable = comparison.get("data_comparability", {})
    for key in ("same_model", "same_dataset_manifest", "same_dataset_files", "same_knowledge_bundle",
                "same_prompts", "same_contracts", "same_embedded_config"):
        if comparable.get(key) is not True:
            raise VerificationError(f"comparison 缺少可比性證據：{key}")
    runtime_hash = comparison.get("runtime_hash_comparison", {})
    if (runtime_hash.get("scope") != "111 source files: src/**/*.py and scripts/*interview*.py, sorted relative path + NUL + raw bytes"
            or runtime_hash.get("original") != old_program or runtime_hash.get("diagnostic") != new_program
            or "unconfirmed" not in str(runtime_hash.get("root_cause", "")).lower()):
        raise VerificationError("comparison runtime-hash scope/change/root-cause caveat 不符")
    result_text = str(comparison.get("result", ""))
    if result_text.strip().rstrip("。") != "本次補跑未重現先前 HTTP 400；根因未確認":
        raise VerificationError("comparison 結論須限定未重現且根因未確認")

    statistics = read_json(supplement / "researcher-only/statistics.json")
    base_stats = read_json(archive / "researcher-only/statistics.json")
    provenance = read_json(supplement / "researcher-only/provenance.json")
    if statistics.get("protocol") != "fixed-script-48.supplement.v1":
        raise VerificationError("supplement statistics protocol 不符")
    if (statistics.get("baseline_statistics", {}).get("path") != "researcher-only/statistics.json"
            or statistics.get("baseline_statistics", {}).get("sha256") != sha256((archive / "researcher-only/statistics.json").read_bytes())):
        raise VerificationError("supplement statistics 未連結原始48場統計 bytes/hash")
    if (provenance.get("baseline_statistics_sha256") != statistics["baseline_statistics"]["sha256"]
            or provenance.get("original_failure_sha256") != old_sha
            or provenance.get("diagnostic_run_sha256") != new_sha):
        raise VerificationError("supplement provenance hash 對帳失敗")
    manifest_sha = sha256((archive / "artifact_manifest.json").read_bytes())
    baseline_manifest_sha = str(provenance.get("baseline_archive_manifest_sha256", ""))
    config_sha = sha256((archive / "researcher-only/raw/runtime24/config.json").read_bytes())
    if (not re.fullmatch(r"[0-9a-f]{64}", baseline_manifest_sha)
            or provenance.get("baseline_artifact_count") != 151
            or provenance.get("config_file_sha256") != config_sha
            or not re.fullmatch(r"[0-9a-f]{64}", manifest_sha)):
        raise VerificationError("supplement provenance baseline/config/manifest 引用無效")
    scoring = statistics.get("scoring", {})
    if scoring.get("four_metric_manual_scores") != "pending" or scoring.get("formal_outcome_rates") is not None:
        raise VerificationError("supplement statistics 不得改人工評分狀態或產生正式結果")
    selected = statistics.get("selected_48", {})
    all_consumed = statistics.get("all_consumed", {})
    if selected.get("baseline") != base_stats.get("selected_48"):
        raise VerificationError("supplement selected_48 baseline 與原始統計不完全相同")
    if all_consumed.get("baseline") != base_stats.get("all_consumed_including_failed_attempts"):
        raise VerificationError("supplement all_consumed baseline 與原始統計不完全相同")

    all_rows, source_sessions = _supplement_records(archive)
    mapping = read_json(supplement / "researcher-only/reviewer-mapping.json")
    replacement = mapping.get("replacement") if isinstance(mapping, dict) else None
    if not isinstance(replacement, dict):
        raise VerificationError("supplement reviewer-mapping replacement row 缺漏")
    if (replacement.get("reviewer_packet"), replacement.get("reviewer"), replacement.get("alias"),
            replacement.get("condition")) != ("1", 1, "R18", expected_condition):
        raise VerificationError("supplement mapping 盲評分派/條件不符原 reviewer-1 R18")
    old_ref, new_ref = replacement.get("old", {}), replacement.get("new", {})
    if (old_ref.get("run_id"), old_ref.get("session_id"), old_ref.get("path"), old_ref.get("sha256")) != (
            old_run.get("run_id"), old_session.get("session_id"), "researcher-only/raw/v4/DEV-002-B-distributed.json", old_sha):
        raise VerificationError("supplement mapping 未保留原失敗 run 的連結")
    new_rel = "supplement/researcher-only/raw/diagnostic-DEV-002-B-distributed-20261214-184318.json"
    if (new_ref.get("run_id"), new_ref.get("session_id"), new_ref.get("path"), new_ref.get("sha256")) != (
            new_run.get("run_id"), new_session.get("session_id"), new_rel, new_sha):
        raise VerificationError("supplement mapping replacement source identity/hash 不符")
    selected_rows = []
    for row in base_map:
        item = source_sessions.get((str(row.get("run_id")), str(row.get("session_id"))))
        if item is None:
            raise VerificationError(f"無法由原始來源還原 selected session：{row.get('alias')}")
        selected_rows.append(item["session"])
    if len(selected_rows) != 48 or len({row.get("session_id") for row in selected_rows}) != 48:
        raise VerificationError("supplement baseline selected cohort 不完整/重複")
    adjusted_rows = [row for row in selected_rows if row.get("session_id") != old_session.get("session_id")]
    adjusted_rows.append(new_session)
    all_consumed_rows = [item["session"] for item in all_rows]
    all_with_diagnostic = [*all_consumed_rows, new_session]
    pricing = base_stats["selected_48"]["pricing_basis"]
    note = base_stats["selected_48"]["cost_completeness_note"]
    expected_selected = _supplement_summary(adjusted_rows, "selected_48", pricing, note)
    expected_selected["api_attempts_unique"] = expected_selected["api_attempts"]
    expected_all = _supplement_summary(all_with_diagnostic, "all_consumed", pricing, note)
    expected_all["api_attempts_unique"] = expected_all["api_attempts"]
    if not _same_structure(selected.get("replacement_adjusted"), expected_selected):
        raise VerificationError("replacement-adjusted selected_48 statistics 與 raw runs 重算不符")
    if not _same_structure(all_consumed.get("with_diagnostic"), expected_all):
        raise VerificationError("all_consumed with_diagnostic statistics 與 raw runs 重算不符")

    strat = statistics.get("stratified", {})
    expected_strat = {
        "selected_by_group": (base_stats["selected_by_group"], _supplement_group_stats(adjusted_rows, ("group",), pricing, note)),
        "selected_by_case": (base_stats["selected_by_case"], _supplement_group_stats(adjusted_rows, ("case_id",), pricing, note)),
        "selected_by_disclosure_style": (base_stats["selected_by_disclosure_style"], _supplement_group_stats(adjusted_rows, ("disclosure_style",), pricing, note)),
        "selected_by_group_case_disclosure_style": (base_stats["selected_by_group_case_disclosure_style"], _supplement_group_stats(adjusted_rows, ("group", "case_id", "disclosure_style"), pricing, note)),
        "all_consumed_by_group": (base_stats["all_consumed_by_group"], _supplement_group_stats(all_with_diagnostic, ("group",), pricing, note)),
        "all_consumed_by_case": (base_stats["all_consumed_by_case"], _supplement_group_stats(all_with_diagnostic, ("case_id",), pricing, note)),
        "all_consumed_by_disclosure_style": (base_stats["all_consumed_by_disclosure_style"], _supplement_group_stats(all_with_diagnostic, ("disclosure_style",), pricing, note)),
    }
    for key, (baseline, adjusted) in expected_strat.items():
        if strat.get(key, {}).get("baseline") != baseline or not _same_structure(strat.get(key, {}).get(
                "replacement_adjusted" if key.startswith("selected_") else "with_diagnostic"), adjusted):
            raise VerificationError(f"supplement stratified statistics 與 raw run 重算不符：{key}")

    # Reviewer-facing files may change only the replacement alias. Reviewer 2
    # and all other transcripts remain byte-exact; workbook inputs stay blank.
    if (supplement / "reviewer-index.csv").read_bytes() != (archive / "reviewer-index.csv").read_bytes():
        raise VerificationError("supplement reviewer-index.csv 不應改變盲碼索引")
    reviewer_transcripts = {}
    for reviewer in (1, 2):
        base_dir = archive / f"reviewer-{reviewer}/transcripts"
        new_dir = supplement / f"reviewer-{reviewer}/transcripts"
        expected_aliases = {f"R{i:02d}" for i in range((reviewer - 1) * 24 + 1, reviewer * 24 + 1)}
        files = {path.stem: path for path in new_dir.glob("*.txt")} if new_dir.is_dir() else {}
        if set(files) != expected_aliases:
            raise VerificationError(f"supplement reviewer-{reviewer} transcript alias 集合不符")
        changed = []
        for alias, path in files.items():
            source = base_dir / path.name
            if not source.is_file():
                raise VerificationError(f"supplement transcript 缺原始檔：{reviewer}/{alias}")
            if path.read_bytes() != source.read_bytes():
                changed.append(alias)
            content = path.read_text(encoding="utf-8")
            for phrase in BLIND_FORBIDDEN:
                if phrase.casefold() in content.casefold():
                    raise VerificationError(f"supplement transcript {alias} 洩漏盲化字串：{phrase}")
            if any(pattern.search(content) for pattern in BLIND_LABEL_PATTERNS) or LOCAL_PATH.search(content):
                raise VerificationError(f"supplement transcript {alias} 洩漏組別、prompt版本或本機路徑")
            if EMAIL.search(content.encode("utf-8")):
                raise VerificationError(f"supplement transcript {alias} 含 email")
        if reviewer == 1 and changed != ["R18"]:
            raise VerificationError(f"supplement reviewer-1 除 R18 外不得改逐字稿：{changed}")
        if reviewer == 2 and changed:
            raise VerificationError(f"supplement reviewer-2 transcripts 必須全部 byte-exact：{changed}")
        reviewer_transcripts[reviewer] = files
    new_transcript = reviewer_transcripts[1]["R18"].read_text(encoding="utf-8")
    for turn in new_session.get("visible_transcript", []):
        text = turn.get("text")
        if not isinstance(text, str) or text not in new_transcript:
            raise VerificationError("supplement R18 transcript 與 diagnostic visible_transcript 不符")
    workbooks = []
    for reviewer in (1, 2):
        path = supplement / f"reviewer-{reviewer}/reviewer-{reviewer}-blank-review.xlsx"
        workbooks.append(verify_workbook(path, reviewer))
    if ((supplement / "reviewer-2/reviewer-2-blank-review.xlsx").read_bytes()
            != (archive / "reviewer-2/reviewer-2-blank-review.xlsx").read_bytes()):
        raise VerificationError("supplement reviewer-2 workbook 必須 byte-exact 保留")
    old_sheets = _xlsx_sheet_xml(archive / "reviewer-1/reviewer-1-blank-review.xlsx")
    new_sheets = _xlsx_sheet_xml(supplement / "reviewer-1/reviewer-1-blank-review.xlsx")
    if set(old_sheets) != set(new_sheets) or {name for name in old_sheets if old_sheets[name] != new_sheets[name]} != {"R18"}:
        raise VerificationError("supplement reviewer-1 workbook 只能更新 R18 worksheet")

    print_result = {"status": "verified", "replacement_run_sha256": new_sha,
                    "old_failure_sha256": old_sha, "selected_sessions": 48,
                    "all_consumed_baseline": 65, "reviewer_1_replaced_alias": "R18",
                    "reviewer_1_unchanged_aliases": 23, "reviewer_2_byte_exact": True,
                    "workbooks": workbooks,
                    "selected_calls_baseline": base_stats["selected_48"]["api_attempts"],
                    "selected_calls_adjusted": expected_selected["api_attempts"],
                    "all_consumed_calls_baseline": base_stats["all_consumed_including_failed_attempts"]["api_attempts"],
                    "all_consumed_calls_with_diagnostic": expected_all["api_attempts"]}
    return print_result


def verify_archive(archive_dir: Path, *, handoff_zip: Path | None = None,
                   v3_runtime: Path = DEFAULT_V3_RUNTIME, v4_runtime: Path = DEFAULT_V4_RUNTIME,
                   v3_dataset: Path | None = None, v4_dataset: Path = DEFAULT_V4_DATASET,
                   supplement_dir: Path | None = None) -> dict[str, Any]:
    archive = archive_dir.resolve()
    if not archive.is_dir():
        raise VerificationError(f"封存目錄不存在：{archive}")
    manifest_result = verify_artifact_manifest(archive)
    required = {
        "README.md", "artifact_manifest.json", "reviewer-index.csv",
        "researcher-only/reviewer-mapping.json", "researcher-only/reviewer-mapping.csv",
        "researcher-only/source-integrity.json", "researcher-only/statistics.json",
        "researcher-only/integration.json", "researcher-only/pricing-basis.json",
        "researcher-only/raw/v4/ledger.json", "researcher-only/raw/runtime24/main-run.json",
        "researcher-only/reviewer-1-payload.json", "researcher-only/reviewer-2-payload.json",
        "reviewer-1/reviewer-1-blank-review.xlsx", "reviewer-2/reviewer-2-blank-review.xlsx",
    }
    missing = sorted(name for name in required if not (archive / name).is_file())
    if missing:
        raise VerificationError(f"封存缺必要檔案：{missing}")

    integration = read_json(archive / "researcher-only/integration.json")
    stats = read_json(archive / "researcher-only/statistics.json")
    integrity = read_json(archive / "researcher-only/source-integrity.json")
    raw_ledger_path = archive / "researcher-only/raw/v4/ledger.json"
    ledger_raw = raw_ledger_path.read_bytes()
    ledger = json.loads(ledger_raw.decode("utf-8-sig"))
    if integration.get("protocol") != "fixed-script-48.integration.v1" or integration.get("status") != "source_integrated_review_pending":
        raise VerificationError("integration.json protocol/status 不符未評分封存")
    if integration.get("selected_session_count") != 48 or integration.get("selected_unique_session_ids") != 48:
        raise VerificationError("integration.json selected session 數不是48")
    if integration.get("scoring_status") != "not_scored":
        raise VerificationError("封存狀態不應已評分")
    if stats.get("scoring", {}).get("four_metric_manual_scores") != "pending" or stats.get("scoring", {}).get("formal_outcome_rates") is not None:
        raise VerificationError("執行統計應保留人工評分待評，不應產出正式結果")
    if stats.get("selected_48", {}).get("session_entries") != 48:
        raise VerificationError("statistics.selected_48 條件數不是48")

    rows = integration.get("selected_session_lineage")
    if not isinstance(rows, list) or len(rows) != 48:
        raise VerificationError("integration selected_session_lineage 缺漏或不是48列")
    identity_rows = []
    for row in rows:
        identity_rows.append({"case_id": row.get("case_id"), "group": row.get("group"),
                              "script_version": row.get("script_version"), "session_id": row.get("session_id"),
                              "alias": None, "reviewer_packet": None})
    if {(r["case_id"], r["group"], r["script_version"]) for r in identity_rows} != EXPECTED:
        raise VerificationError("selected_session_lineage 條件矩陣不完整")
    if len({r["session_id"] for r in identity_rows}) != 48:
        raise VerificationError("selected_session_lineage session_id 重複")

    mapping = read_json(archive / "researcher-only/reviewer-mapping.json")
    if not isinstance(mapping, list):
        raise VerificationError("reviewer-mapping.json 須為列陣")
    assignment_result = verify_assignment_rows(mapping)
    selected_by_identity = {(r["case_id"], r["group"], r["script_version"]): r for r in rows}
    for assignment in mapping:
        key = (assignment.get("case_id"), assignment.get("group"), assignment.get("script_version"))
        source = selected_by_identity.get(key)
        if source is None or source.get("session_id") != assignment.get("session_id"):
            raise VerificationError(f"mapping 與選取來源 session 對不上：{assignment.get('alias')}")
    csv_rows = list(csv.DictReader((archive / "researcher-only/reviewer-mapping.csv").open(encoding="utf-8-sig", newline="")))
    if len(csv_rows) != 48 or {(r.get("alias"), r.get("session_id")) for r in csv_rows} != {(r.get("alias"), r.get("session_id")) for r in mapping}:
        raise VerificationError("reviewer-mapping.csv 與 JSON 對不上")

    aliases_by_reviewer = {1: set(), 2: set()}
    for row in mapping:
        reviewer = int(row["reviewer_packet"])
        aliases_by_reviewer[reviewer].add(row["alias"])
    for reviewer in (1, 2):
        alias_dir = archive / f"reviewer-{reviewer}/transcripts"
        expected_aliases = aliases_by_reviewer[reviewer]
        files = {path.stem: path for path in alias_dir.glob("*.txt")} if alias_dir.is_dir() else {}
        if set(files) != expected_aliases:
            raise VerificationError(f"reviewer-{reviewer} transcripts 與 mapping 對不上")
        for alias, path in files.items():
            text = path.read_text(encoding="utf-8")
            for phrase in BLIND_FORBIDDEN:
                if phrase.casefold() in text.casefold():
                    raise VerificationError(f"盲評 transcript {alias} 洩漏條件字串：{phrase}")
            if any(pattern.search(text) for pattern in BLIND_LABEL_PATTERNS):
                raise VerificationError(f"盲評 transcript {alias} 含模型組別標籤或 prompt 版本")
            if LOCAL_PATH.search(text) or EMAIL.search(text.encode("utf-8")):
                raise VerificationError(f"盲評 transcript {alias} 含本機路徑或 email")

    # Verify the raw v4 ledger and each condition artifact without modifying them.
    new_conditions = ledger.get("conditions")
    if not isinstance(new_conditions, list) or len(new_conditions) != 24:
        raise VerificationError("raw v4 ledger 必須保留24個條件")
    expected_new = {(case, group, version) for case in ("DEV-001", "DEV-002", "DEV-004", "DEV-008")
                    for group in GROUPS for version in VERSIONS}
    seen_new = set()
    v4_raw_files = {path.name: path for path in (archive / "researcher-only/raw/v4").glob("*.json")}
    for condition in new_conditions:
        key = (condition.get("case_id"), condition.get("group"), condition.get("script_version"))
        if key in seen_new:
            raise VerificationError("raw v4 ledger 條件重複")
        seen_new.add(key)
        filename = Path(str(condition.get("output_path", ""))).name or str(condition.get("file", ""))
        result_path = v4_raw_files.get(filename)
        if result_path is None:
            # Integration stores files with their original basename.
            filename = str(condition.get("file", ""))
            result_path = v4_raw_files.get(filename)
        if result_path is None or sha256(result_path.read_bytes()) != condition.get("run_sha256"):
            raise VerificationError(f"raw v4 condition artifact 缺漏或 hash 不符：{key}")
        if condition.get("status") == "halted_api_error":
            if key != ("DEV-002", "B", "distributed") or condition.get("run_status") != "failed":
                raise VerificationError("raw v4 API failure 的條件/狀態與來源例外不符")
            failed_run = json.loads(result_path.read_text(encoding="utf-8-sig"))
            failed_schedule = failed_run.get("schedule", [])
            if len(failed_schedule) != 1 or failed_schedule[0].get("status") != "failed":
                raise VerificationError("v4 API failure 的原始 run/session 狀態不符")
            if not any(row.get("provider_status") == 400 and row.get("provider_error_type") == "BadRequestError"
                       for row in _usage_rows(failed_schedule[0])):
                raise VerificationError("v4 API failure 缺少 HTTP 400 BadRequestError 呼叫紀錄")
    if seen_new != expected_new:
        raise VerificationError("raw v4 ledger 條件矩陣不完整")
    if integration.get("all_consumed_session_entries", 0) < 65:
        raise VerificationError("all-consumed 未涵蓋舊與新批次 raw sessions")

    # Source-copy inventory must point at the copied raw artifacts and preserve their hashes.
    raw_rows = integration.get("raw_inputs")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise VerificationError("integration.raw_inputs 缺漏")
    for row in raw_rows:
        relative = _safe_manifest_path(row.get("path"))
        copied = archive / relative
        if not copied.is_file() or copied.stat().st_size != row.get("size_bytes") or sha256(copied.read_bytes()) != row.get("sha256"):
            raise VerificationError(f"raw input 複製 bytes/hash 不符：{relative}")
    if sha256(ledger_raw) != next((row.get("sha256") for row in raw_rows if row.get("path", "").endswith("raw/v4/ledger.json")), None):
        raise VerificationError("raw v4 ledger 與來源 inventory hash 不符")

    # Preserve source-provided failures/early stops. The raw inputs are not rewritten.
    v4_early = 0
    for condition in new_conditions:
        result_file = v4_raw_files.get(Path(str(condition.get("output_path", ""))).name)
        if result_file is None:
            result_file = v4_raw_files.get(str(condition.get("file", "")))
        if result_file is None:
            raise VerificationError(f"v4 raw run 缺漏：{condition.get('condition_id')}")
        run = json.loads(result_file.read_text(encoding="utf-8-sig"))
        schedule = run.get("schedule", [])
        if len(schedule) != 1:
            raise VerificationError(f"v4 raw run 應恰有一場：{result_file.name}")
        if (schedule[0].get("early_termination") is True
                or schedule[0].get("early_termination_reason")
                or schedule[0].get("end_reason") == "early_termination"
                or condition.get("error_type") == "early_termination"):
            v4_early += 1
    if v4_early < 1:
        raise VerificationError("v4 raw ledger 未保留早停例外紀錄")
    run_statistics = _verify_run_statistics(archive, stats, rows,
                                            [path for name, path in v4_raw_files.items() if name != "ledger.json"])
    source_copy_result = verify_source_copies(archive, handoff_zip, v3_runtime, v4_runtime,
                                              v3_dataset, v4_dataset)

    # Generated metadata may be portable; original raw source files may carry
    # historical paths and are allowed only because their exact hashes are checked above.
    for path in _metadata_files(archive):
        raw = path.read_bytes()
        if LOCAL_PATH.search(raw.decode("utf-8", "ignore")):
            raise VerificationError(f"新產生的 metadata 含本機絕對路徑：{path.relative_to(archive)}")
        if EMAIL.search(raw) or any(pattern.search(raw) for pattern in SECRET_PATTERNS):
            raise VerificationError(f"metadata 命中 email 或機密憑證樣式：{path.relative_to(archive)}")
    for path in (archive / "researcher-only/raw").rglob("*"):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if EMAIL.search(raw) or any(pattern.search(raw) for pattern in SECRET_PATTERNS):
            raise VerificationError(f"raw source 命中 email 或機密憑證樣式：{path.relative_to(archive)}")
    supplement_result = None
    supplement_path = supplement_dir or (archive / "supplement")
    if supplement_path.is_dir():
        supplement_result = verify_supplement(archive, supplement_path)
    readme = (archive / "README.md").read_text(encoding="utf-8")
    if "raw" not in readme.lower() or "路徑" not in readme:
        raise VerificationError("README 應說明原始來源檔保留其內嵌路徑")
    if "絕對路徑" not in readme or "原始" not in readme:
        raise VerificationError("README 應說明只有 byte-exact 原始來源可能保留舊絕對路徑")
    if not any(phrase in readme for phrase in ("未評", "待評", "未完成評分")):
        raise VerificationError("README 未明示目前人工評分仍待評")
    if not all(phrase in readme for phrase in ("研究者暫定", "臨床審查", "臨床金標")):
        raise VerificationError("README 未明示參考資料的暫定與非臨床金標狀態")
    if supplement_result is not None and not all(phrase in readme for phrase in ("補充診斷封存", "兩次 runtime source hash 不同", "根因未確認", "實際供應商費用不明")):
        raise VerificationError("README 未說明補充 cohort、runtime hash 差異、未確認根因與費用限制")
    if not all(metric in readme for metric in METRICS):
        raise VerificationError("README 未列出沿用的四項人工指標")
    workbook_results = [verify_workbook(archive / f"reviewer-{n}/reviewer-{n}-blank-review.xlsx", n) for n in (1, 2)]
    return {"status": "verified", "archive_dir": archive.as_posix(), "manifest": manifest_result,
            "selected_sessions": 48, "new_conditions": 24, "run_statistics": run_statistics,
            "review_assignment": assignment_result, "source_copies": source_copy_result,
            "workbooks": workbook_results, "supplement": supplement_result}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE,
                        help="整合封存資料夾（唯讀）")
    parser.add_argument("--handoff-zip", type=Path,
                        help="外部 handoff ZIP（必須是固定 SHA-256；未指定時使用固定 Git blob）")
    parser.add_argument("--v3-runtime-dir", type=Path, default=DEFAULT_V3_RUNTIME)
    parser.add_argument("--v4-runtime-dir", type=Path, default=DEFAULT_V4_RUNTIME)
    parser.add_argument("--v3-dataset-dir", type=Path)
    parser.add_argument("--v4-dataset-dir", type=Path, default=DEFAULT_V4_DATASET)
    parser.add_argument("--supplement-dir", type=Path,
                        help="獨立補充 reviewer package 位置（預覽驗收；基準 archive 仍由 --archive-dir 指定）")
    args = parser.parse_args(argv)
    try:
        result = verify_archive(args.archive_dir, handoff_zip=args.handoff_zip,
                               v3_runtime=args.v3_runtime_dir, v4_runtime=args.v4_runtime_dir,
                               v3_dataset=args.v3_dataset_dir, v4_dataset=args.v4_dataset_dir,
                               supplement_dir=args.supplement_dir)
    except (VerificationError, OSError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
