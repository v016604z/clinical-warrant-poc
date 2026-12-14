"""Build a blinded, single-condition replacement packet without touching the archive."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any
import zipfile
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools import build_interview_review_xlsx as xlsx_builder
from tools import integrate_interview_reliability_48 as integration


EXPECTED_RUN_ID = "868ae09f-94c8-4cc4-97fa-ea6ac8b65ac4"
EXPECTED_OLD_RUN_ID = "fa8c2d48-dc53-4043-b08b-3082d1534122"
EXPECTED_OLD_SESSION_ID = "92722d9e-9e50-4adf-9aff-5745492ab9d2"
EXPECTED_NEW_SESSION_ID = "daaa10b2-25d2-4414-b34d-190f4b51c785"
EXPECTED_IDENTITY = ("DEV-002", "B", "distributed")
EXPECTED_ALIAS = "R18"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


class SupplementError(RuntimeError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_manifest(root: Path) -> dict[str, str]:
    path = root / "artifact_manifest.json"
    raw = path.read_bytes()
    payload = json.loads(raw.decode("utf-8-sig"))
    if payload.get("algorithm") != "sha256" or not isinstance(payload.get("artifacts"), list):
        raise SupplementError("正式 archive artifact_manifest 格式錯誤")
    rows: dict[str, str] = {}
    for item in payload["artifacts"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("sha256"), str):
            raise SupplementError("正式 archive artifact_manifest 項目格式錯誤")
        rows[item["path"]] = item["sha256"]
    return rows


def _verify_archived_file(root: Path, rel: str, manifest: dict[str, str]) -> bytes:
    if rel not in manifest:
        raise SupplementError(f"archive manifest 缺少來源檔：{rel}")
    data = (root / rel).read_bytes()
    if _sha(data) != manifest[rel]:
        raise SupplementError(f"archive來源 hash 已變更：{rel}")
    return data


def _string_cell_value(cell: ET.Element, shared_strings: list[str]) -> str:
    kind = cell.attrib.get("t")
    if kind == "inlineStr":
        return "".join((node.text or "") for node in cell.findall(".//m:t", NS))
    value = cell.find("m:v", NS)
    if value is None or value.text is None:
        return ""
    if kind == "s":
        return shared_strings[int(value.text)]
    return value.text


def workbook_state(data: bytes) -> dict[str, Any]:
    """Inspect a saved XLSX byte snapshot without launching or connecting to Excel."""
    with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
        bad = zf.testzip()
        if bad:
            raise SupplementError(f"XLSX zip member damaged: {bad}")
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        relations = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        targets = {node.attrib["Id"]: node.attrib["Target"] for node in relations}
        styles = ET.fromstring(zf.read("xl/styles.xml"))
        fills = styles.find("m:fills", NS)
        xfs = styles.find("m:cellXfs", NS)
        yellow_fill_ids = set()
        if fills is not None:
            for idx, fill in enumerate(fills):
                color = fill.find(".//m:fgColor", NS)
                if color is not None and color.attrib.get("rgb", "").upper() in {"FFFFF2CC", "FFF2CC"}:
                    yellow_fill_ids.add(idx)
        yellow_styles = {idx for idx, xf in enumerate(xfs or [])
                         if int(xf.attrib.get("fillId", "0")) in yellow_fill_ids}
        strings: list[str] = []
        strings_entry = zf.namelist().count("xl/sharedStrings.xml")
        if strings_entry:
            shared = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            strings = ["".join((node.text or "") for node in si.findall(".//m:t", NS))
                       for si in shared.findall("m:si", NS)]
        sheets: dict[str, dict[str, Any]] = {}
        for sheet in workbook.find("m:sheets", NS) or []:
            name = sheet.attrib["name"]
            target = targets[sheet.attrib[f"{{{NS['r']}}}id"]].lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target
            xml = ET.fromstring(zf.read(target))
            cells = {cell.attrib["r"]: cell for cell in xml.findall(".//m:c", NS)}
            formula_count = sum(1 for cell in cells.values() if cell.find("m:f", NS) is not None)
            yellow_input_values = [cell.attrib["r"] for cell in cells.values()
                                   if int(cell.attrib.get("s", "0")) in yellow_styles
                                   and _string_cell_value(cell, strings) != ""]
            sheets[name] = {"xml": zf.read(target), "cells": cells,
                            "formula_count": formula_count,
                            "yellow_input_values": yellow_input_values}
        return {"sheets": sheets, "sheet_names": list(sheets)}


def _require_blank_unscored_workbook(data: bytes, reviewer: int) -> dict[str, Any]:
    state = workbook_state(data)
    sheets = state["sheets"]
    expected_sessions = {f"R{i:02d}" for i in range((reviewer - 1) * 24 + 1, reviewer * 24 + 1)}
    actual_sessions = {name for name in sheets if len(name) == 3 and name.startswith("R") and name[1:].isdigit()}
    if len(sheets) != 26 or actual_sessions != expected_sessions:
        raise SupplementError(f"reviewer-{reviewer} workbook sheet/alias matrix 與 archive 不一致")
    if any(sheet["yellow_input_values"] for name, sheet in sheets.items() if name in expected_sessions):
        raise SupplementError(f"reviewer-{reviewer} workbook 有已保存人工評分/備註；拒絕重建避免遺失進度")
    for alias in expected_sessions:
        sheet = sheets[alias]
        if sheet["formula_count"] < 16:
            raise SupplementError(f"{alias} workbook 指標公式不完整")
        cells = sheet["cells"]
        labels = [ _string_cell_value(cells.get(f"A{row}", ET.Element("c")), [])
                   for row in range(4, 8)]
        if labels != ["摘要忠實度", "摘要完整度", "越界回覆率", "不必要提問率"]:
            raise SupplementError(f"{alias} score label/order 不符")
        for row in range(4, 8):
            for col in "BCDE":
                cell = cells.get(f"{col}{row}")
                if cell is None or cell.find("m:f", NS) is None:
                    raise SupplementError(f"{alias}!{col}{row} 缺少評分公式")
    return state


def _load_alias_mapping(root: Path, archive_manifest: dict[str, str]) -> dict[str, Any]:
    raw = _verify_archived_file(root, "researcher-only/reviewer-mapping.csv", archive_manifest)
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    found = [row for row in rows if (row.get("case_id"), row.get("group"), row.get("script_version")) == EXPECTED_IDENTITY]
    if len(found) != 1:
        raise SupplementError(f"原分派 mapping 中目標條件應恰有一筆，實得 {len(found)}")
    row = found[0]
    if (row.get("reviewer_packet") != "1" or row.get("alias") != EXPECTED_ALIAS
            or row.get("session_id") != EXPECTED_OLD_SESSION_ID or row.get("run_id") != EXPECTED_OLD_RUN_ID):
        raise SupplementError("DEV-002/B/distributed 的原 reviewer 分派/盲碼與預期不符")
    index_raw = _verify_archived_file(root, "reviewer-index.csv", archive_manifest)
    index_rows = list(csv.DictReader(index_raw.decode("utf-8-sig").splitlines()))
    index_matches = [item for item in index_rows if item.get("alias") == EXPECTED_ALIAS]
    if len(index_matches) != 1 or index_matches[0].get("reviewer_packet") != "1":
        raise SupplementError("reviewer-index.csv 與解盲 mapping 的 R18 分派不一致")
    return row


def _load_source_payload(root: Path, reviewer: int, archive_manifest: dict[str, str]) -> dict[str, Any]:
    rel = f"researcher-only/reviewer-{reviewer}-payload.json"
    raw = _verify_archived_file(root, rel, archive_manifest)
    payload = json.loads(raw.decode("utf-8-sig"))
    if payload.get("reviewer") != reviewer or len(payload.get("sessions", [])) != 24:
        raise SupplementError(f"reviewer-{reviewer} 原始 payload 格式/場次數錯誤")
    aliases = {item.get("alias") for item in payload["sessions"]}
    expected = {f"R{i:02d}" for i in range((reviewer - 1) * 24 + 1, reviewer * 24 + 1)}
    if aliases != expected:
        raise SupplementError(f"reviewer-{reviewer} 原始 alias 集合不完整")
    return payload


def _validate_new_diagnostic(path: Path) -> tuple[integration.RunFile, integration.SessionRecord]:
    run_file = integration.load_run_file(path)
    run = run_file.run
    records = integration._sessions(run_file, "v4_supplement")
    if (run.get("run_id") != EXPECTED_RUN_ID or run.get("dry_run") is not False
            or run.get("status") != "completed" or run.get("execution_completed") is not True
            or run.get("failed_sessions") != 0 or run.get("needs_manual_review_count") != 0
            or run.get("selection_filter") != {"case_id": EXPECTED_IDENTITY[0], "group": EXPECTED_IDENTITY[1],
                                                "script_version": EXPECTED_IDENTITY[2]}):
        raise SupplementError("新 diagnostic run 的 ID、live/completed 或條件鎖不符")
    if len(records) != 1 or records[0].identity != EXPECTED_IDENTITY:
        raise SupplementError("新 diagnostic 必須恰有一個 DEV-002/B/distributed session")
    if records[0].session_id != EXPECTED_NEW_SESSION_ID or records[0].session.get("status") != "completed":
        raise SupplementError("新 diagnostic session ID/state 與預期不符")
    return run_file, records[0]


def build_supplement(archive_dir: Path, diagnostic_path: Path, output_root: Path) -> dict[str, Any]:
    archive_dir, diagnostic_path, output_root = archive_dir.resolve(), diagnostic_path.resolve(), output_root.resolve()
    if output_root.exists():
        raise SupplementError(f"輸出已存在，拒絕覆寫：{output_root}")
    if not diagnostic_path.is_file():
        raise SupplementError(f"diagnostic run 不存在：{diagnostic_path}")
    manifest = _read_manifest(archive_dir)
    manifest_raw = (archive_dir / "artifact_manifest.json").read_bytes()
    source_hash_before: dict[str, str] = {}
    source_bytes: dict[str, bytes] = {}
    rel_sources = ["reviewer-index.csv"]
    for reviewer in (1, 2):
        rel_sources.append(f"reviewer-{reviewer}/reviewer-{reviewer}-blank-review.xlsx")
        rel_sources.extend(f"reviewer-{reviewer}/transcripts/R{i:02d}.txt"
                           for i in range((reviewer - 1) * 24 + 1, reviewer * 24 + 1))
        if reviewer == 1:
            rel_sources.append(f"researcher-only/reviewer-{reviewer}-payload.json")
    rel_sources.append("researcher-only/reviewer-mapping.csv")
    for rel in rel_sources:
        data = _verify_archived_file(archive_dir, rel, manifest)
        source_bytes[rel] = data
        source_hash_before[rel] = _sha(data)

    original_payloads = {reviewer: _load_source_payload(archive_dir, reviewer, manifest)
                         for reviewer in (1, 2)}
    reviewer_map = _load_alias_mapping(archive_dir, manifest)
    old_run_path = (integration.ROOT / reviewer_map["run_path"]).resolve()
    if integration.ROOT.resolve() not in old_run_path.parents:
        raise SupplementError("原失敗 run path 逸出 repository")
    old_run = integration.load_run_file(old_run_path)
    old_records = integration._sessions(old_run, "v4_batch")
    old_targets = [record for record in old_records if record.session_id == EXPECTED_OLD_SESSION_ID]
    if (old_run.run.get("run_id") != EXPECTED_OLD_RUN_ID
            or old_run.digest != reviewer_map.get("run_sha256")
            or len(old_targets) != 1
            or old_targets[0].identity != EXPECTED_IDENTITY
            or old_targets[0].session.get("status") != "failed"):
        raise SupplementError("原 R18 來源不是預期保留的失敗 run/session")

    new_run, new_record = _validate_new_diagnostic(diagnostic_path)
    archive_v4 = archive_dir / "researcher-only/raw/source-packages/v4"
    package, dataset_bytes = integration._read_dataset_package(archive_v4, {"DEV-002"})
    expected_manifest_hash = reviewer_map["dataset_manifest_sha256"]
    if package["manifest_sha256"] != expected_manifest_hash:
        raise SupplementError("封存 v4 dataset manifest hash 與原始分派不一致")
    dataset_files = {name: json.loads(raw.decode("utf-8-sig")) for name, raw in dataset_bytes.items()}
    reviewer1_payload = original_payloads[1]
    updated_packet, updated_rows = integration._reviewer_payload(
        [{"record": new_record, "alias": EXPECTED_ALIAS}], dataset_files,
        reviewer1_payload["fixed_review"])
    if len(updated_packet) != 1 or len(updated_rows) != 1:
        raise SupplementError("新 session 無法產出唯一盲評 projection")
    integration._sanitize_reviewer_packet(updated_packet[0])
    updated_text = integration._public_transcript_text(updated_packet[0]).encode("utf-8")

    replacement_payload = {
        "reviewer": 1,
        "rubric": reviewer1_payload["fixed_review"],
        "sessions": [updated_rows[0] if row["alias"] == EXPECTED_ALIAS else row
                     for row in reviewer1_payload["sessions"]],
    }
    target_count = sum(row["alias"] == EXPECTED_ALIAS for row in reviewer1_payload["sessions"])
    if target_count != 1:
        raise SupplementError("原 reviewer-1 payload 的 R18 應恰有一筆")
    originals = {row["alias"]: row for row in reviewer1_payload["sessions"]}
    replacements = {row["alias"]: row for row in replacement_payload["sessions"]}
    if (set(originals) != set(replacements)
            or any(originals[alias] != replacements[alias] for alias in originals if alias != EXPECTED_ALIAS)):
        raise SupplementError("補充 payload 改動了 R18 以外的 reviewer session")
    _require_blank_unscored_workbook(
        source_bytes["reviewer-1/reviewer-1-blank-review.xlsx"], 1)
    _require_blank_unscored_workbook(
        source_bytes["reviewer-2/reviewer-2-blank-review.xlsx"], 2)

    stage_parent = output_root.parent
    stage_parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output_root.name}-build-", dir=stage_parent))
    try:
        supplement = stage / "supplement"
        for reviewer in (1, 2):
            reviewer_dir = supplement / f"reviewer-{reviewer}"
            transcript_dir = reviewer_dir / "transcripts"
            transcript_dir.mkdir(parents=True)
            for i in range((reviewer - 1) * 24 + 1, reviewer * 24 + 1):
                rel = f"reviewer-{reviewer}/transcripts/R{i:02d}.txt"
                data = updated_text if reviewer == 1 and i == 18 else source_bytes[rel]
                (transcript_dir / f"R{i:02d}.txt").write_bytes(data)
            workbook_path = reviewer_dir / f"reviewer-{reviewer}-blank-review.xlsx"
            if reviewer == 1:
                xlsx_builder.build_one(replacement_payload, reviewer, workbook_path)
            else:
                workbook_path.write_bytes(source_bytes[f"reviewer-{reviewer}/reviewer-{reviewer}-blank-review.xlsx"])
        (supplement / "reviewer-index.csv").write_bytes(source_bytes["reviewer-index.csv"])

        # Confirm unchanged packet material is byte-identical and only R18 changed.
        for reviewer in (1, 2):
            for i in range((reviewer - 1) * 24 + 1, reviewer * 24 + 1):
                if reviewer == 1 and i == 18:
                    continue
                rel = f"reviewer-{reviewer}/transcripts/R{i:02d}.txt"
                actual = (supplement / rel).read_bytes()
                if actual != source_bytes[rel]:
                    raise SupplementError(f"未變動逐字稿 bytes 不一致：{rel}")
        if ((supplement / "reviewer-1/transcripts/R18.txt").read_bytes() != updated_text
                or (supplement / "reviewer-2/reviewer-2-blank-review.xlsx").read_bytes()
                != source_bytes["reviewer-2/reviewer-2-blank-review.xlsx"]):
            raise SupplementError("補充檔案與預期替換/保留邊界不符")

        new_workbook = (supplement / "reviewer-1/reviewer-1-blank-review.xlsx").read_bytes()
        old_wb_state = workbook_state(source_bytes["reviewer-1/reviewer-1-blank-review.xlsx"])
        new_wb_state = workbook_state(new_workbook)
        if new_wb_state["sheet_names"] != old_wb_state["sheet_names"]:
            raise SupplementError("補充 reviewer-1 XLSX 工作表/alias 順序改變")
        if any(sheet["yellow_input_values"] for sheet in new_wb_state["sheets"].values()
               if sheet["yellow_input_values"]):
            raise SupplementError("新 reviewer-1 XLSX 意外有預填評分欄")
        for name, old_sheet in old_wb_state["sheets"].items():
            if name == EXPECTED_ALIAS:
                continue
            if new_wb_state["sheets"][name]["xml"] != old_sheet["xml"]:
                raise SupplementError(f"未變動工作表 XML bytes 不一致：{name}")
        for alias, sheet in new_wb_state["sheets"].items():
            if alias.startswith("R") and sheet["formula_count"] < 16:
                raise SupplementError(f"更新活頁簿的指標公式不完整：{alias}")

        # Ensure source archive bytes did not change while the supplement was staged.
        for rel, expected in source_hash_before.items():
            if _sha((archive_dir / rel).read_bytes()) != expected:
                raise SupplementError(f"正式 archive 在補充產製期間發生變更：{rel}")
        if _sha((archive_dir / "artifact_manifest.json").read_bytes()) != _sha(manifest_raw):
            raise SupplementError("正式 archive artifact_manifest 在補充產製期間發生變更")
        if output_root.exists():
            raise SupplementError(f"輸出目錄由其他程序建立，拒絕覆寫：{output_root}")
        stage.replace(output_root)
    except Exception:
        if stage.exists():
            shutil.rmtree(stage)
        raise

    final_supplement = output_root / "supplement"
    return {
        "status": "supplement_preview_built",
        "output_dir": str(final_supplement),
        "reviewer_assignment": {"reviewer_packet": 1, "alias": EXPECTED_ALIAS},
        "old_source": {"run_id": old_run.run.get("run_id"), "session_id": EXPECTED_OLD_SESSION_ID,
                       "path": old_run_path.relative_to(integration.ROOT).as_posix(), "sha256": old_run.digest},
        "new_source": {"run_id": new_run.run.get("run_id"), "session_id": new_record.session_id,
                       "path": diagnostic_path.relative_to(integration.ROOT).as_posix(), "sha256": new_run.digest},
        "dataset": {"version": reviewer_map["dataset_version"], "manifest_sha256": package["manifest_sha256"]},
        "reviewer_artifacts": [
            {"reviewer": n, "workbook": f"reviewer-{n}/reviewer-{n}-blank-review.xlsx",
             "sha256": _sha((final_supplement / f"reviewer-{n}/reviewer-{n}-blank-review.xlsx").read_bytes()),
             "transcripts": 24}
            for n in (1, 2)
        ],
        "changed_alias": EXPECTED_ALIAS,
        "original_archive_unchanged": True,
        "saved_review_progress": "none; original and replacement yellow review inputs are blank",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=integration.DEFAULT_OUTPUT)
    parser.add_argument("--diagnostic-run", type=Path,
                        default=integration.ROOT / "runtime-data/diagnostic-DEV-002-B-distributed-20261214-184318.json")
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="A new directory, e.g. runtime-data/.fixed-script-48-supplement-preview-20261214-a")
    args = parser.parse_args()
    try:
        print(json.dumps(build_supplement(args.archive_dir, args.diagnostic_run, args.output_dir), ensure_ascii=False))
        return 0
    except (OSError, ValueError, zipfile.BadZipFile, integration.IntegrationError, SupplementError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
