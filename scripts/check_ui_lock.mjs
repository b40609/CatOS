import fs from "node:fs";
import path from "node:path";

function matchesPlatformList(list, current) {
  if (!Array.isArray(list) || list.length === 0) return true;
  const negatives = list.filter((item) => typeof item === "string" && item.startsWith("!"));
  const positives = list.filter((item) => typeof item === "string" && !item.startsWith("!"));
  if (negatives.some((item) => item.slice(1) === current)) return false;
  if (positives.length > 0 && !positives.includes(current)) return false;
  return true;
}

function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function checkUiLock(uiDir) {
  const lockPath = path.join(uiDir, "package-lock.json");
  const installedPath = path.join(uiDir, "node_modules", ".package-lock.json");
  const lock = readJson(lockPath);
  const installed = readJson(installedPath);
  if (!lock || (lock.lockfileVersion !== 2 && lock.lockfileVersion !== 3) || typeof lock.packages !== "object") {
    return "invalid package-lock.json";
  }
  if (
    !installed ||
    (installed.lockfileVersion !== 2 && installed.lockfileVersion !== 3) ||
    typeof installed.packages !== "object"
  ) {
    return "invalid node_modules/.package-lock.json";
  }

  for (const [key, entry] of Object.entries(lock.packages)) {
    if (!key.startsWith("node_modules/") || !entry || typeof entry !== "object") continue;
    const actual = installed.packages[key];
    if (!actual) {
      if (entry.optional === true) {
        const osOk = matchesPlatformList(entry.os, process.platform);
        const cpuOk = matchesPlatformList(entry.cpu, process.arch);
        if (!osOk || !cpuOk) continue;
      }
      return `missing package: ${key}`;
    }
    if (entry.version && actual.version !== entry.version) {
      return `version mismatch for ${key}: got ${actual.version}, want ${entry.version}`;
    }
    if (entry.integrity && actual.integrity !== entry.integrity) {
      return `integrity mismatch for ${key}`;
    }
    const pkgDir = path.join(uiDir, key);
    if (!fs.existsSync(pkgDir) || !fs.statSync(pkgDir).isDirectory()) {
      return `missing directory: ${key}`;
    }
  }
  return null;
}

const uiDir = process.argv[2];
if (!uiDir) {
  process.stderr.write("usage: node scripts/check_ui_lock.mjs <ui-dir>\n");
  process.exit(1);
}

try {
  const problem = checkUiLock(path.resolve(uiDir));
  if (problem) {
    process.stderr.write(`${problem}\n`);
    process.exit(1);
  }
} catch (error) {
  process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
  process.exit(1);
}
