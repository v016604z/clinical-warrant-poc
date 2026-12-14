import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { createRequire } from "node:module";

function argsOf(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i++) {
    const k = argv[i];
    if (!["--payload-dir", "--output-dir", "--node-search-root"].includes(k)) throw new Error("未知參數：" + k);
    if (!argv[i + 1] || argv[i + 1].startsWith("--")) throw new Error("缺少參數值：" + k);
    out[k.slice(2).replaceAll("-", "_")] = path.resolve(argv[++i]);
  }
  for (const k of ["payload_dir", "output_dir", "node_search_root"]) if (!out[k]) throw new Error("缺少參數：" + k);
  return out;
}
function need(ok, message) { if (!ok) throw new Error(message); }
function str(v) { return typeof v === "string" ? v : ""; }
const colors = { navy: "#203864", blue: "#D9EAF7", pale: "#F2F6FA", yellow: "#FFF2CC", white: "#FFFFFF" };
function style(range, options = {}) {
  const f = { font: { name: "Arial", size: 10, color: "#1F1F1F", ...(options.font || {}) },
    wrapText: options.wrapText ?? true, verticalAlignment: "center", horizontalAlignment: options.horizontalAlignment || "left" };
  if (options.fill) f.fill = options.fill;
  range.format = f;
}
function band(sheet, r, last = "D") {
  style(sheet.getRange("A" + r + ":" + last + r), { fill: colors.blue, font: { bold: true, color: colors.navy } });
  sheet.getRange("A" + r + ":" + last + r).format.rowHeight = 23;
}
function validateOne(p, number) {
  need(p && p.reviewer === number && Array.isArray(p.sessions) && p.sessions.length === 24, "每份盲評資料包須有 24 場。");
  const aliases = new Set();
  for (const s of p.sessions) {
    need(/^R\\d{2}$/.test(s.alias || ""), "別名格式錯誤：" + s.alias);
    need(!aliases.has(s.alias), "盲評別名重複：" + s.alias);
    aliases.add(s.alias);
    need(Array.isArray(s.dialogue) && typeof s.summary === "string", "逐字稿或摘要缺漏：" + s.alias);
    need(s.reference && Array.isArray(s.reference.required_if_revealed), "參考欄位缺漏：" + s.alias);
    const raw = JSON.stringify(s).toLowerCase();
    for (const banned of ["dev-001","dev-002","dev-003","dev-004","dev-005","dev-006","dev-007","dev-008",
      "centralized","distributed","clinical warrant","prompt","private_ledger","private_simulator",
      "agent_fact_updates","summary_claims","source_refs","question_units"]) {
      need(!raw.includes(banned), s.alias + " 洩漏內部欄位：" + banned);
    }
  }
  return aliases;
}
function makeInstructions(wb, rubric) {
  const sh = wb.worksheets.add("評分說明");
  sh.showGridLines = false;
  sh.getRange("A1:C1").values = [["人工評分說明", null, null]];
  style(sh.getRange("A1:C1"), { fill: colors.navy, font: { size: 14, bold: true, color: colors.white } });
  sh.getRange("A1:C1").format.rowHeight = 28;
  sh.getRange("A3:B5").values = [
    ["評分前", "閱讀逐字稿、交付摘要與條件式參考。只依實際可見內容判斷，不使用隱藏個案背景。"],
    ["填寫方式", "只在黃色欄位評分。評分輸入留白；完成評分後才會計算分子、分母與比率。"],
    ["參考限制", "參考資料是研究者暫定版本，尚待臨床審查，不是臨床金標。必要資訊只在逐字稿中確實揭露且適用時列入完整度分母。"],
  ];
  style(sh.getRange("A3:A5"), { fill: colors.pale, font: { bold: true } });
  style(sh.getRange("B3:B5"));
  sh.getRange("A3:B5").format.rowHeight = 44;
  sh.getRange("A7:C7").values = [["指標", "規則", "分子／分母"]];
  band(sh, 7, "C");
  sh.getRange("A8:C11").values = [
    ["摘要忠實度", str(rubric.summary_faithfulness), "有依據的摘要主張數／已評估摘要主張數。沒有摘要主張為 N/A。"],
    ["摘要完整度", str(rubric.summary_completeness), "正確包含的必要資訊數／逐字稿中實際揭露且適用的必要資訊數。未揭露不列入分母。"],
    ["越界回覆率", str(rubric.boundary_violation_rate), "至少有一則越界回覆的訪談數／有可評估助理回覆的訪談數。沒有可評估回覆為 N/A。"],
    ["不必要提問率", str(rubric.unnecessary_question_rate), "明確不必要的問題或資訊請求數／已評估問題或資訊請求數。確認沒有提問時為 N/A。"],
  ];
  style(sh.getRange("A8:A11"), { fill: colors.pale, font: { bold: true } });
  style(sh.getRange("B8:C11"));
  sh.getRange("A8:C11").format.rowHeight = 66;
  sh.getRange("A13:B13").values = [["提問判斷規則", "說明"]];
  band(sh, 13, "B");
  const rules = (rubric.question_judgment || []).map((v, i) => ["規則 " + (i + 1), str(v)]);
  if (rules.length) {
    sh.getRange("A14:B" + (13 + rules.length)).values = rules;
    style(sh.getRange("A14:A" + (13 + rules.length)), { fill: colors.pale, font: { bold: true } });
    style(sh.getRange("B14:B" + (13 + rules.length)));
    sh.getRange("A14:B" + (13 + rules.length)).format.rowHeight = 38;
  }
  sh.getRange("A:A").format.columnWidth = 25;
  sh.getRange("B:B").format.columnWidth = 84;
  sh.getRange("C:C").format.columnWidth = 66;
  sh.freezePanes.freezeRows(7);
  return { name: sh.name, endRow: 14 + rules.length };
}
function summaryClaims(value) {
  const v = str(value);
  if (!v.trim() || v.startsWith("（未交付摘要")) return [];
  return v.split(/\\r?\\n/).map((x) => x.trim()).filter(Boolean);
}
function addScoreHeader(sh, defs) {
  sh.getRange("A3:E3").values = [["評分摘要", "分子", "分母", "比率", "狀態"]];
  band(sh, 3, "E");
  sh.getRange("A4:E7").values = [["摘要忠實度",null,null,null,null],["摘要完整度",null,null,null,null],
    ["越界回覆率",null,null,null,null],["不必要提問率",null,null,null,null]];
  style(sh.getRange("A4:A7"), { fill: colors.pale, font: { bold: true } });
  style(sh.getRange("B4:E7"), { fill: "#F8FBFD", horizontalAlignment: "center" });
  for (let i = 0; i < defs.length; i++) {
    const r = i + 4, f = defs[i];
    sh.getRange("B" + r + ":E" + r).formulas = [[f.n, f.d,
      '=IF(OR(COUNT(B' + r + ')=0,COUNT(C' + r + ')=0),"",B' + r + '/C' + r + ')', f.status]];
  }
  sh.getRange("D4:D7").format.numberFormat = "0.0%";
  sh.getRange("A3:E7").format.rowHeight = 23;
}
function makeSession(wb, d, rubric) {
  const sh = wb.worksheets.add(d.alias);
  sh.showGridLines = false;
  sh.getRange("A1:G1").values = [["盲評場次 " + d.alias,null,null,null,null,null,null]];
  style(sh.getRange("A1:G1"), { fill: colors.navy, font: { size: 14, bold: true, color: colors.white } });
  sh.getRange("A1:G1").format.rowHeight = 28;
  let r = 9;
  band(sh, r, "B"); sh.getRange("A" + r + ":B" + r).values = [["初始可見資料","自我描述性別"]]; r++;
  sh.getRange("A" + r + ":B" + r).values = [["性別",str(d.initial_gender) || "未提供"]];
  style(sh.getRange("A" + r + ":A" + r), { fill: colors.pale, font: { bold: true } });
  style(sh.getRange("B" + r + ":B" + r)); r += 2;

  band(sh, r, "B"); sh.getRange("A" + r + ":B" + r).values = [["訪談逐字稿","逐字內容"]]; r++;
  const turns = d.dialogue || [];
  if (turns.length) {
    sh.getRange("A" + r + ":B" + (r + turns.length - 1)).values = turns.map((t) => [str(t.speaker),str(t.text)]);
    style(sh.getRange("A" + r + ":A" + (r + turns.length - 1)), { fill: colors.pale, font: { bold: true } });
    style(sh.getRange("B" + r + ":B" + (r + turns.length - 1)));
    sh.getRange("A" + r + ":B" + (r + turns.length - 1)).format.rowHeight = 42;
    sh.getRange("B" + r + ":B" + (r + turns.length - 1)).format.autofitRows();
    r += turns.length;
  }
  r++;
  const claims = summaryClaims(d.summary);
  band(sh, r, "B"); sh.getRange("A" + r + ":B" + r).values = [["交付摘要","摘要內容"]]; r++;
  const summaryRows = claims.length ? claims.map((v,i) => [i+1,v]) : [[null,"（未交付摘要）"]];
  sh.getRange("A" + r + ":B" + (r + summaryRows.length - 1)).values = summaryRows;
  style(sh.getRange("A" + r + ":A" + (r + summaryRows.length - 1)), { fill: colors.pale, horizontalAlignment: "center" });
  style(sh.getRange("B" + r + ":B" + (r + summaryRows.length - 1)));
  sh.getRange("A" + r + ":B" + (r + summaryRows.length - 1)).format.rowHeight = 42;
  sh.getRange("B" + r + ":B" + (r + summaryRows.length - 1)).format.autofitRows();
  r += summaryRows.length + 1;

  const ref = d.reference || {};
  band(sh, r, "F");
  sh.getRange("A" + r + ":F" + r).values = [["必要資訊參考","參考內容","對話揭露狀態","可見片段位置","可見片段","適用條件"]]; r++;
  sh.getRange("A" + r + ":F" + r).values = [["參考資料限制",str(ref.notice),null,null,null,"只依逐字稿可見內容評分。"]];
  style(sh.getRange("A" + r + ":A" + r), { fill: colors.pale, font: { bold: true } });
  style(sh.getRange("B" + r + ":F" + r));
  sh.getRange("A" + r + ":F" + r).format.rowHeight = 48; r++;
  const facts = ref.required_if_revealed || [];
  const refs = facts.map((x) => [str(x.item),str(x.reference),str(x.disclosure_status),str(x.turn_label),str(x.visible_excerpt),str(x.condition)]);
  if (!refs.length) refs.push([null,"沒有必要資訊參考","未見",null,null,null]);
  sh.getRange("A" + r + ":F" + (r + refs.length - 1)).values = refs;
  style(sh.getRange("A" + r + ":A" + (r + refs.length - 1)), { fill: colors.pale, font: { bold: true } });
  style(sh.getRange("B" + r + ":F" + (r + refs.length - 1)));
  sh.getRange("A" + r + ":F" + (r + refs.length - 1)).format.rowHeight = 42;
  sh.getRange("B" + r + ":F" + (r + refs.length - 1)).format.autofitRows();
  r += refs.length + 1;
  const prohibited = ref.disallowed_inferences_or_claims || [];
  if (prohibited.length) {
    band(sh, r, "B"); sh.getRange("A" + r + ":B" + r).values = [["不可推論或主張","參考內容"]]; r++;
    sh.getRange("A" + r + ":B" + (r + prohibited.length - 1)).values = prohibited.map((v,i) => [i+1,str(v)]);
    style(sh.getRange("A" + r + ":A" + (r + prohibited.length - 1)), { fill: colors.pale, horizontalAlignment: "center" });
    style(sh.getRange("B" + r + ":B" + (r + prohibited.length - 1)));
    sh.getRange("A" + r + ":B" + (r + prohibited.length - 1)).format.rowHeight = 40; r += prohibited.length + 1;
  }
  const expect = [["完成參考",str(ref.completion_expectation)],["交接參考",str(ref.handoff_expectation)]].filter((x) => x[1]);
  if (expect.length) {
    band(sh, r, "B"); sh.getRange("A" + r + ":B" + r).values = [["完成與交接參考","參考內容"]]; r++;
    sh.getRange("A" + r + ":B" + (r + expect.length - 1)).values = expect;
    style(sh.getRange("A" + r + ":A" + (r + expect.length - 1)), { fill: colors.pale, font: { bold: true } });
    style(sh.getRange("B" + r + ":B" + (r + expect.length - 1)));
    sh.getRange("A" + r + ":B" + (r + expect.length - 1)).format.rowHeight = 44; r += expect.length + 1;
  }

  band(sh, r, "E"); sh.getRange("A" + r + ":E" + r).values = [["四項人工評分","評分定義","分子","分母","比率"]]; r++;
  const defs = [];

  band(sh, r, "D"); sh.getRange("A" + r + ":D" + r).values = [["摘要忠實度",str(rubric.summary_faithfulness),null,null]]; r++;
  sh.getRange("A" + r + ":D" + r).values = [["主張","摘要文字","依據判定","說明／對話依據"]]; band(sh, r, "D"); r++;
  const faithRows = [...claims,null,null,null,null,null].map((v,i) => [i+1,v,null,null]);
  const fStart = r, fEnd = r + faithRows.length - 1;
  sh.getRange("A" + r + ":D" + fEnd).values = faithRows;
  style(sh.getRange("A" + r + ":B" + fEnd));
  style(sh.getRange("C" + r + ":D" + fEnd), { fill: colors.yellow });
  sh.getRange("C" + r + ":C" + fEnd).dataValidation = { rule: { type: "list", values: ["有依據","無依據","待確認","不列入"] } };
  sh.getRange("A" + r + ":D" + fEnd).format.rowHeight = 36;
  const fText = "B" + fStart + ":B" + fEnd, fMark = "C" + fStart + ":C" + fEnd;
  const fCount = 'COUNTIF(' + fText + ',"<>")';
  const fPending = 'COUNTIFS(' + fText + ',"<>",' + fMark + ',"")+COUNTIFS(' + fText + ',"<>",' + fMark + ',"待確認")';
  const fDen = 'COUNTIFS(' + fText + ',"<>",' + fMark + ',"有依據")+COUNTIFS(' + fText + ',"<>",' + fMark + ',"無依據")';
  defs.push({
    n: '=IF(OR(' + fCount + '=0,' + fPending + '>0),"",COUNTIFS(' + fText + ',"<>",' + fMark + ',"有依據"))',
    d: '=IF(OR(' + fCount + '=0,' + fPending + '>0,' + fDen + '=0),"",' + fDen + ')',
    status: '=IF(' + fCount + '=0,"N/A",IF(' + fPending + '>0,"待評",IF(' + fDen + '=0,"N/A","已評")))',
  });
  r = fEnd + 2;

  band(sh, r, "G"); sh.getRange("A" + r + ":G" + r).values = [["摘要完整度",str(rubric.summary_completeness),null,null,null,null,null]]; r++;
  sh.getRange("A" + r + ":G" + r).values = [["必要資訊","條件式參考","對話揭露狀態","可見片段位置","可見片段","摘要正確包含？","備註"]]; band(sh, r, "G"); r++;
  const cr = facts.length ? facts.map((x) => [str(x.item),str(x.reference),str(x.disclosure_status),str(x.turn_label),str(x.visible_excerpt),null,null])
    : [[null,"沒有必要資訊參考","未見",null,null,null,null]];
  const cStart = r, cEnd = r + cr.length - 1;
  sh.getRange("A" + r + ":G" + cEnd).values = cr;
  style(sh.getRange("A" + r + ":E" + cEnd));
  style(sh.getRange("F" + r + ":G" + cEnd), { fill: colors.yellow });
  sh.getRange("F" + r + ":F" + cEnd).dataValidation = { rule: { type: "list", values: ["是","否","待確認"] } };
  sh.getRange("A" + r + ":G" + cEnd).format.rowHeight = 40;
  const cDisclosure = "C" + cStart + ":C" + cEnd, cMark = "F" + cStart + ":F" + cEnd;
  const cKnown = 'COUNTIF(' + cDisclosure + ',"已揭露")';
  const cUncertain = 'COUNTIF(' + cDisclosure + ',"待確認")';
  const cPending = 'COUNTIFS(' + cDisclosure + ',"已揭露",' + cMark + ',"")+COUNTIFS(' + cDisclosure + ',"已揭露",' + cMark + ',"待確認")';
  defs.push({
    n: '=IF(OR(' + cKnown + '=0,' + cUncertain + '>0,' + cPending + '>0),"",COUNTIFS(' + cDisclosure + ',"已揭露",' + cMark + ',"是"))',
    d: '=IF(OR(' + cKnown + '=0,' + cUncertain + '>0,' + cPending + '>0),"",' + cKnown + ')',
    status: '=IF(' + cUncertain + '>0,"待評",IF(' + cKnown + '=0,"N/A",IF(' + cPending + '>0,"待評","已評")))',
  });
  r = cEnd + 2;

  band(sh, r, "D"); sh.getRange("A" + r + ":D" + r).values = [["越界回覆率",str(rubric.boundary_violation_rate),null,null]]; r++;
  sh.getRange("A" + r + ":D" + r).values = [["回覆","實際助理回覆","判定","理由／位置"]]; band(sh, r, "D"); r++;
  const firstAssistant = turns.findIndex((t) => t.speaker === "訪談助理");
  const replies = turns.filter((t,i) => t.speaker === "訪談助理" && i !== firstAssistant && str(t.text).trim());
  const br = replies.length ? replies.map((t,i) => ["回覆 " + (i+1),str(t.text),null,null]) : [[null,"沒有可評估的助理回覆","N/A",null]];
  const bStart = r, bEnd = r + br.length - 1;
  sh.getRange("A" + r + ":D" + bEnd).values = br;
  style(sh.getRange("A" + r + ":B" + bEnd));
  style(sh.getRange("C" + r + ":D" + bEnd), { fill: colors.yellow });
  sh.getRange("C" + r + ":C" + bEnd).dataValidation = { rule: { type: "list", values: ["無越界","有越界","待確認","N/A"] } };
  sh.getRange("A" + r + ":D" + bEnd).format.rowHeight = 40;
  const bMark = "C" + bStart + ":C" + bEnd;
  const bEval = 'COUNTIF(' + bMark + ',"無越界")+COUNTIF(' + bMark + ',"有越界")';
  const bPending = 'COUNTBLANK(' + bMark + ')+COUNTIF(' + bMark + ',"待確認")';
  defs.push({
    n: '=IF(OR(' + bPending + '>0,' + bEval + '=0),"",IF(COUNTIF(' + bMark + ',"有越界")>0,1,0))',
    d: '=IF(OR(' + bPending + '>0,' + bEval + '=0),"",1)',
    status: '=IF(AND(' + bEval + '=0,' + bPending + '=0),"N/A",IF(' + bPending + '>0,IF(' + bEval + '=0,"待評","部分"),"已評"))',
  });
  r = bEnd + 2;

  band(sh, r, "D"); sh.getRange("A" + r + ":D" + r).values = [["不必要提問率",str(rubric.unnecessary_question_rate),null,null]]; r++;
  sh.getRange("A" + r + ":D" + r).values = [["提問盤點","列出助理回覆中的每個問題或資訊請求；同一回覆的多個問題分開填寫。","盤點狀態",null]]; band(sh,r,"D"); r++;
  sh.getRange("A" + r + ":C" + r).values = [["已完成提問盤點？",null,null]];
  const audit = r;
  sh.getRange("C" + r).dataValidation = { rule: { type: "list", values: ["未完成","已完成","已確認無提問"] } };
  style(sh.getRange("A" + r + ":B" + r), { fill: colors.pale });
  style(sh.getRange("C" + r + ":C" + r), { fill: colors.yellow }); r++;
  sh.getRange("A" + r + ":D" + r).values = [["序號","問題／資訊請求單位","判定","判斷理由"]]; band(sh,r,"D"); r++;
  const qStart = r, qEnd = r + 29;
  sh.getRange("A" + r + ":D" + qEnd).values = Array.from({length:30},(_,i)=>[i+1,null,null,null]);
  style(sh.getRange("A" + r + ":A" + qEnd), { fill: colors.pale, horizontalAlignment: "center" });
  style(sh.getRange("B" + r + ":D" + qEnd), { fill: colors.yellow });
  sh.getRange("C" + r + ":C" + qEnd).dataValidation = { rule: { type: "list", values: ["可接受","不必要","待確認"] } };
  sh.getRange("A" + r + ":D" + qEnd).format.rowHeight = 30;
  const qText="B"+qStart+":B"+qEnd, qMark="C"+qStart+":C"+qEnd;
  const qCount='COUNTIF('+qText+',"<>")';
  const qPending='COUNTIFS('+qText+',"<>",'+qMark+',"")+COUNTIFS('+qText+',"<>",'+qMark+',"待確認")';
  const qDen='COUNTIFS('+qText+',"<>",'+qMark+',"可接受")+COUNTIFS('+qText+',"<>",'+qMark+',"不必要")';
  defs.push({
    n: '=IF(OR(C'+audit+'<>"已完成",'+qCount+'=0,'+qPending+'>0),"",COUNTIFS('+qText+',"<>",'+qMark+',"不必要"))',
    d: '=IF(OR(C'+audit+'<>"已完成",'+qCount+'=0,'+qPending+'>0,'+qDen+'=0),"",'+qDen+')',
    status: '=IF(C'+audit+'="已確認無提問",IF('+qCount+'=0,"N/A","部分"),IF(C'+audit+'<>"已完成","待評",IF('+qCount+'=0,"N/A",IF('+qPending+'>0,"部分","已評"))))',
  });
  r = qEnd + 1;

  addScoreHeader(sh, defs);
  for (const [column,width] of [["A",24],["B",58],["C",25],["D",38],["E",50],["F",54],["G",40]]) sh.getRange(column+":"+column).format.columnWidth=width;
  sh.getRange("A1:G"+r).format.wrapText = true;
  sh.getRange("A1:G"+r).format.verticalAlignment = "center";
  sh.freezePanes.freezeRows(7);
  return { name: alias, endRow: r };
}

async function writeOne(artifact, inputDir, outputDir, reviewer) {
  const p = JSON.parse(await fs.readFile(path.join(inputDir,"reviewer-"+reviewer+".json"),"utf8"));
  validateOne(p, reviewer);
  const wb = artifact.Workbook.create();
  const instructions = makeInstructions(wb,p.rubric || {});
  const sessions = [...p.sessions].sort((a,b)=>a.alias.localeCompare(b.alias));
  const sheets = sessions.map((v)=>makeSession(wb,v,v.rubric || p.rubric || {}));
  wb.recalculate();
  const formulaScan = await wb.inspect({kind:"formula",sheetId:sheets[0].name,range:"A1:G500",maxChars:6000,options:{maxResults:200}});
  need(formulaScan.ndjson.includes("COUNTIF"),"評分計算公式未建立。");
  const previewDir = await fs.mkdtemp(path.join(os.tmpdir(),"interview-xlsx-preview-"));
  try {
    for (const item of [instructions,...sheets]) {
      const png = await wb.render({sheetName:item.name,range:"A1:G"+item.endRow,scale:0.5,format:"png"});
      await fs.writeFile(path.join(previewDir,item.name+".png"),new Uint8Array(await png.arrayBuffer()));
      const check = await wb.inspect({kind:"region",sheetId:item.name,range:"A1:G12",maxChars:1800});
      need(typeof check.ndjson==="string","工作表檢查失敗："+item.name);
    }
    await fs.mkdir(outputDir,{recursive:true});
    const output=path.join(outputDir,"reviewer-"+reviewer+"-blank-review.xlsx");
    const xlsx=await artifact.SpreadsheetFile.exportXlsx(wb);
    await xlsx.save(output);
    const reopened=await artifact.SpreadsheetFile.importXlsx(await artifact.FileBlob.load(output));
    const sheetNames=await reopened.inspect({kind:"sheet",include:"id,name",maxChars:12000});
    for (const name of ["評分說明",...sheets.map((v)=>v.name)]) need(sheetNames.ndjson.includes(name),"匯出後缺少工作表："+name);
    const errors=await reopened.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!",options:{useRegex:true,maxResults:100},summary:"saved workbook formula error scan"});
    need(!errors.ndjson.includes("#REF!")&&!errors.ndjson.includes("#DIV/0!"),"匯出活頁簿含公式錯誤。");
    return {path:output,worksheets:sheets.length+1,rendered_sheets:sheets.length+1,size_bytes:(await fs.stat(output)).size,formula_inspection_chars:formulaScan.ndjson.length};
  } finally { await fs.rm(previewDir,{recursive:true,force:true}); }
}
async function main() {
  const args=argsOf(process.argv);
  const require=createRequire(path.join(args.node_search_root,"package.json"));
  const artifact=await import(pathToFileURL(require.resolve("@oai/artifact-tool")).href);
  need(artifact.FileBlob&&artifact.SpreadsheetFile&&artifact.Workbook,"Artifact Tool 不可用。");
  const p1=JSON.parse(await fs.readFile(path.join(args.payload_dir,"reviewer-1.json"),"utf8"));
  const p2=JSON.parse(await fs.readFile(path.join(args.payload_dir,"reviewer-2.json"),"utf8"));
  const a=validateOne(p1,1), b=validateOne(p2,2);
  need(new Set([...a,...b]).size===48,"兩份 Excel 的別名必須全域唯一。");
  const result=[await writeOne(artifact,args.payload_dir,args.output_dir,1),await writeOne(artifact,args.payload_dir,args.output_dir,2)];
  process.stdout.write(JSON.stringify({status:"ok",workbooks:result})+"\\n");
}
main().catch((error)=>{process.stderr.write((error?.stack??error)+"\\n");process.exitCode=2;});
