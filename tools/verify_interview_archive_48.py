"""Independently verify a fixed-script 48-session review archive.

Read-only: this checker never creates or edits files in the archive. It uses
only the Python standard library and does not run interviews or call services.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT / "evaluation-results/fixed-script-48"
DEFAULT_HANDOFF_ZIP = ROOT / "handoff/interview-experiment-48.zip"
DEFAULT_V3_RUNTIME = ROOT / "runtime-data/interview-reliability-24-20261214-010147"
DEFAULT_V4_RUNTIME = ROOT / "runtime-data/interview-reliability-v4-live-20261214-01"
DEFAULT_V3_DATASET = ROOT / "evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213"
DEFAULT_V4_DATASET = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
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


def verify_artifact_manifest(archive: Path) -> dict[str, Any]:
    manifest_path = archive / "artifact_manifest.json"
    if not manifest_path.is_file():
        raise VerificationError("缺少 artifact_manifest.json")
    if not (archive / ".gitattributes").is_file():
        raise VerificationError("封存缺少 .gitattributes")
    source_attributes = ROOT / "evaluation-results/fixed-script-24/.gitattributes"
    if source_attributes.is_file() and (archive / ".gitattributes").read_bytes() != source_attributes.read_bytes():
        raise VerificationError("封存 .gitattributes 未逐位元沿用既有24場封存")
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

    actual = {p.relative_to(archive).as_posix(): p for p in archive.rglob("*") if p.is_file()}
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


def verify_source_copies(archive: Path, handoff_zip: Path, v3_runtime: Path, v4_runtime: Path,
                         v3_dataset: Path, v4_dataset: Path) -> dict[str, Any]:
    """Compare all 45 handoff ZIP members byte-for-byte with runtime and archive copies."""
    if not handoff_zip.is_file():
        raise VerificationError(f"找不到交接 ZIP：{handoff_zip}")
    try:
        zf = zipfile.ZipFile(handoff_zip)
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

    package_rows = []
    for label, source in (("v3", v3_dataset), ("v4", v4_dataset)):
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
    return {"zip_sha256": sha256(handoff_zip.read_bytes()), "zip_entries": 45,
            "zip_runtime_archive_bytes_match": True, "source_packages": package_rows}


def verify_archive(archive_dir: Path, *, handoff_zip: Path = DEFAULT_HANDOFF_ZIP,
                   v3_runtime: Path = DEFAULT_V3_RUNTIME, v4_runtime: Path = DEFAULT_V4_RUNTIME,
                   v3_dataset: Path = DEFAULT_V3_DATASET, v4_dataset: Path = DEFAULT_V4_DATASET) -> dict[str, Any]:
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
    readme = (archive / "README.md").read_text(encoding="utf-8")
    if "raw" not in readme.lower() or "路徑" not in readme:
        raise VerificationError("README 應說明原始來源檔保留其內嵌路徑")
    if "絕對路徑" not in readme or "原始" not in readme:
        raise VerificationError("README 應說明只有 byte-exact 原始來源可能保留舊絕對路徑")
    if not any(phrase in readme for phrase in ("未評", "待評", "未完成評分")):
        raise VerificationError("README 未明示目前人工評分仍待評")
    if not all(phrase in readme for phrase in ("研究者暫定", "臨床審查", "臨床金標")):
        raise VerificationError("README 未明示參考資料的暫定與非臨床金標狀態")
    if not all(metric in readme for metric in METRICS):
        raise VerificationError("README 未列出沿用的四項人工指標")
    workbook_results = [verify_workbook(archive / f"reviewer-{n}/reviewer-{n}-blank-review.xlsx", n) for n in (1, 2)]
    return {"status": "verified", "archive_dir": archive.as_posix(), "manifest": manifest_result,
            "selected_sessions": 48, "new_conditions": 24, "run_statistics": run_statistics,
            "review_assignment": assignment_result, "source_copies": source_copy_result,
            "workbooks": workbook_results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE,
                        help="整合封存資料夾（唯讀）")
    parser.add_argument("--handoff-zip", type=Path, default=DEFAULT_HANDOFF_ZIP)
    parser.add_argument("--v3-runtime-dir", type=Path, default=DEFAULT_V3_RUNTIME)
    parser.add_argument("--v4-runtime-dir", type=Path, default=DEFAULT_V4_RUNTIME)
    parser.add_argument("--v3-dataset-dir", type=Path, default=DEFAULT_V3_DATASET)
    parser.add_argument("--v4-dataset-dir", type=Path, default=DEFAULT_V4_DATASET)
    args = parser.parse_args(argv)
    try:
        result = verify_archive(args.archive_dir, handoff_zip=args.handoff_zip,
                               v3_runtime=args.v3_runtime_dir, v4_runtime=args.v4_runtime_dir,
                               v3_dataset=args.v3_dataset_dir, v4_dataset=args.v4_dataset_dir)
    except (VerificationError, OSError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
