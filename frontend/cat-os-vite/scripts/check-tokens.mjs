// Guard: app code must use the terminal type scale (text-t1..t5 / text-display) or Tailwind's
// named sizes. Any arbitrary font-size utility (text-[10px], text-[0.7rem], ...) or undefined
// ghost terminal token (text-t0, text-t6..t9, ...) fails the check.
// Run via `npm run check:tokens`; `npm test` runs it first.
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const TARGETS = ['src', 'index.html'];
const FILE_RE = /\.(tsx?|jsx?|css|html)$/;
const ARBITRARY_FONT_SIZE = /text-\[[0-9.]+(?:px|rem|em)\]/g;
const GHOST_TERMINAL_SIZE = /\btext-t(?:0|[6-9]|\d{2,})\b/g;

function* files(path) {
  for (const entry of readdirSync(path, { withFileTypes: true })) {
    const full = join(path, entry.name);
    if (entry.isDirectory()) yield* files(full);
    else if (FILE_RE.test(entry.name)) yield full;
  }
}

const hits = [];
for (const target of TARGETS) {
  const full = join(ROOT, target);
  const list = target.endsWith('.html') ? [full] : [...files(full)];
  for (const file of list) {
    const rel = relative(ROOT, file).split(sep).join('/');
    readFileSync(file, 'utf8').split('\n').forEach((line, i) => {
      for (const match of line.matchAll(ARBITRARY_FONT_SIZE)) hits.push(`${rel}:${i + 1}: ${match[0]}`);
      for (const match of line.matchAll(GHOST_TERMINAL_SIZE)) hits.push(`${rel}:${i + 1}: ${match[0]} (undefined ghost token)`);
    });
  }
}

if (hits.length) {
  console.error(`check:tokens FAILED - ${hits.length} invalid font size token(s); use text-t1..t5 / text-display (10.5/11.5/12.5/13.5/16/24px):`);
  for (const hit of hits) console.error('  ' + hit);
  process.exit(1);
}
console.log('check:tokens OK - no arbitrary or undefined terminal font sizes in src/ or index.html');
