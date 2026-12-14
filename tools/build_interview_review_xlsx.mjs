// Compatibility entry point for the 48-session integration tool.
// Workbook generation lives in Python stdlib so no Artifact Tool install is needed.
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const pythonBuilder = path.join(here, "build_interview_review_xlsx.py");
const args = process.argv.slice(2);
const envPython = process.env.CLINICAL_WARRANT_PYTHON;
const candidates = envPython ? [envPython] : process.platform === "win32"
  ? [path.resolve(here, "..", ".venv", "Scripts", "python.exe"), "python.exe", "py.exe"]
  : [path.resolve(here, "..", ".venv", "bin", "python"), "python3"];

let lastError;
for (const executable of candidates) {
  if (path.isAbsolute(executable) && !fs.existsSync(executable)) continue;
  const prefix = path.basename(executable).toLowerCase() === "py.exe" ? ["-3"] : [];
  const result = spawnSync(executable, [...prefix, pythonBuilder, ...args], { stdio: "inherit", windowsHide: true });
  if (result.error) { lastError = result.error; continue; }
  process.exit(result.status ?? 1);
}
console.error(`Python workbook builder could not start: ${lastError ?? "no Python executable found"}`);
process.exit(2);
