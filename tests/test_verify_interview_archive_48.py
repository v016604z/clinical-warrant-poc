from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_interview_archive_48 as verify  # noqa: E402


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mapping_rows() -> list[dict[str, object]]:
    rows = []
    alias = 1
    for case_index, case_id in enumerate(verify.CASES):
        for group_index, group in enumerate(verify.GROUPS):
            first = "centralized" if (case_index + group_index) % 2 == 0 else "distributed"
            second = "distributed" if first == "centralized" else "centralized"
            for reviewer, version in ((1, first), (2, second)):
                rows.append({"reviewer_packet": reviewer, "alias": f"R{alias:02d}", "case_id": case_id,
                             "group": group, "script_version": version, "session_id": f"session-{alias}"})
                alias += 1
    return rows


def test_artifact_manifest_verifies_every_file_and_detects_mutation(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / ".gitattributes").write_bytes((verify.ROOT / "evaluation-results/fixed-script-24/.gitattributes").read_bytes())
    content = archive / "README.md"
    content.write_text("archive", encoding="utf-8")
    manifest = {"algorithm": "sha256", "artifacts": [
        {"path": "README.md", "size_bytes": content.stat().st_size, "sha256": _hash(content)},
        {"path": ".gitattributes", "size_bytes": (archive / ".gitattributes").stat().st_size,
         "sha256": _hash(archive / ".gitattributes")},
    ]}
    (archive / "artifact_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert verify.verify_artifact_manifest(archive) == {"count": 2, "verified": True}

    content.write_text("changed", encoding="utf-8")
    with pytest.raises(verify.VerificationError, match="bytes/hash 不符"):
        verify.verify_artifact_manifest(archive)


def test_blind_assignment_checks_balanced_strata_and_unique_sessions():
    rows = _mapping_rows()
    assert verify.verify_assignment_rows(rows)["conditions"] == 48
    rows[-1]["session_id"] = rows[0]["session_id"]
    with pytest.raises(verify.VerificationError, match="session_id 缺漏或重複"):
        verify.verify_assignment_rows(rows)


def _write_minimal_xlsx(path: Path, reviewer: int = 1) -> None:
    aliases = [f"R{i:02d}" for i in (range(1, 25) if reviewer == 1 else range(25, 49))]
    names = ["評分說明", "場次索引", *aliases]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        sheet_items = "".join(
            f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i, name in enumerate(names, 1))
        zf.writestr("xl/workbook.xml", f'<workbook xmlns="{verify.NS["m"]}" xmlns:r="{verify.NS["r"]}"><sheets>{sheet_items}</sheets></workbook>')
        rels = "".join(
            f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>'
            for i in range(1, len(names) + 1))
        zf.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{verify.NS["p"]}">{rels}</Relationships>')
        strings = "".join(f"<si><t>{metric}</t></si>" for metric in verify.METRICS)
        zf.writestr("xl/sharedStrings.xml", f'<sst xmlns="{verify.NS["m"]}">{strings}</sst>')
        for i, name in enumerate(names, 1):
            refs = "".join(f'<c r="A{row}" t="s"><v>{idx}</v></c>' for idx, row in enumerate(range(8, 12)))
            score_labels = "".join(f'<c r="A{row}" t="s"><v>{idx}</v></c>' for idx, row in enumerate(range(4, 8)))
            formulas = "" if name in {"評分說明", "場次索引"} else "".join(
                f'<c r="B{row}"><f>IF(1=1,1,0)</f><v>1</v></c>'
                f'<c r="C{row}"><f>IF(1=1,1,0)</f><v>1</v></c>'
                f'<c r="D{row}"><f>IF(1=1,1,0)</f><v>1</v></c>'
                f'<c r="E{row}"><f>IF(1=1,"已評","")</f><v>已評</v></c>'
                for row in range(4, 8))
            if name not in {"評分說明", "場次索引"}:
                formulas = f'<c r="A2"><f>HYPERLINK("#\'場次索引\'!A1","返回場次索引")</f><v>返回場次索引</v></c>' + formulas
            if name == "場次索引":
                index_rows = []
                for row, alias in enumerate(aliases, 4):
                    index_rows.append(f'<c r="A{row}" t="inlineStr"><is><t>{alias}</t></is></c>')
                    index_rows.append(f'<c r="C{row}"><f>HYPERLINK("#\'{alias}\'!A1","開啟場次")</f><v>開啟場次</v></c>')
                formulas = "".join(index_rows)
            if name not in {"評分說明", "場次索引"}:
                formulas = score_labels + formulas
            zf.writestr(f"xl/worksheets/sheet{i}.xml",
                        f'<worksheet xmlns="{verify.NS["m"]}"><sheetData><row r="1">{refs}</row><row r="4">{formulas}</row></sheetData></worksheet>')


def test_xlsx_readback_checks_worksheets_labels_and_formula_cells(tmp_path):
    workbook = tmp_path / "reviewer-1-blank-review.xlsx"
    _write_minimal_xlsx(workbook)
    result = verify.verify_workbook(workbook, reviewer=1)
    assert result["sheets"] == 26
    assert result["formulas"] == 24 * 17 + 24
    assert result["readback"] == "ok"


def test_xlsx_readback_rejects_hidden_internal_sheet(tmp_path):
    workbook = tmp_path / "reviewer-1-blank-review.xlsx"
    _write_minimal_xlsx(workbook)
    with zipfile.ZipFile(workbook, "r") as source:
        members = {name: source.read(name) for name in source.namelist()}
    xml = members["xl/workbook.xml"].decode("utf-8").replace('name="R01" sheetId="3"', 'name="R01" state="hidden" sheetId="3"')
    members["xl/workbook.xml"] = xml.encode("utf-8")
    with zipfile.ZipFile(workbook, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for name, data in members.items():
            target.writestr(name, data)
    with pytest.raises(verify.VerificationError, match="隱藏工作表"):
        verify.verify_workbook(workbook, reviewer=1)
