#!/usr/bin/env node
// wave/knip_unexport.cjs ROOT KNIP_JSON -- remove the `export` of every unused export / exported type knip reports (wave mode).
// knip 5.88's own --fix writes nothing on this repo's full run (its per-issue fix ranges come back empty), so this does the same
// edit from the JSON report: `export function f` -> `function f`; `export { a, b }` loses the unused specifier (the statement goes
// when it empties). A declaration knip flags is kept (only its export goes): whether it is then dead inside its file is a separate
// question for the review batch. Prints a JSON summary.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const [rootArg, reportArg] = process.argv.slice(2);
const root = path.resolve(rootArg);
const ts = require(path.join(root, 'node_modules/typescript'));
const K = ts.SyntaxKind;
const report = JSON.parse(fs.readFileSync(reportArg, 'utf8'));
const want = new Map();   // file -> Set(names)
for (const row of report.issues || []) for (const cat of ['exports', 'types']) for (const it of (row[cat] || []).flat()) {
  if (!it || !it.name) continue;
  if (!want.has(row.file)) want.set(row.file, new Set());
  want.get(row.file).add(it.name);
}
const summary = { files: 0, removed: 0, missed: [] };
for (const [file, names] of want) {
  const abs = path.join(root, file);
  if (!fs.existsSync(abs)) { summary.missed.push(`${file}: missing`); continue; }
  const text = fs.readFileSync(abs, 'utf8');
  const sf = ts.createSourceFile(abs, text, ts.ScriptTarget.Latest, true, /\.[jt]sx$/.test(abs) ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const edits = [];
  const done = new Set();
  for (const s of sf.statements) {
    const exp = s.modifiers?.find(m => m.kind === K.ExportKeyword);
    if (exp && !s.modifiers.some(m => m.kind === K.DefaultKeyword)) {
      let declared = [];
      if (ts.isVariableStatement(s)) declared = s.declarationList.declarations.map(d => ts.isIdentifier(d.name) ? d.name.text : null);
      else if (s.name) declared = [s.name.text];
      if (declared.length && declared.every(n => n && names.has(n))) {
        let end = exp.getEnd();
        while (/\s/.test(text[end])) end++;
        edits.push([exp.getStart(sf), end, '']);
        declared.forEach(n => done.add(n));
      }
    }
    if (ts.isExportDeclaration(s) && s.exportClause && ts.isNamedExports(s.exportClause)) {
      const els = s.exportClause.elements;
      const drop = els.filter(e => names.has(e.name.text));
      if (!drop.length) continue;
      drop.forEach(e => done.add(e.name.text));
      if (drop.length === els.length) { edits.push([s.getFullStart(), s.getEnd(), '']); continue; }
      const keep = els.filter(e => !names.has(e.name.text)).map(e => e.getText(sf));
      edits.push([s.exportClause.getStart(sf), s.exportClause.getEnd(), `{ ${keep.join(', ')} }`]);
    }
  }
  for (const n of names) if (!done.has(n)) summary.missed.push(`${file}: ${n}`);
  if (!edits.length) continue;
  edits.sort((a, b) => b[0] - a[0]);
  let next = text;
  for (const [a, b, r] of edits) next = next.slice(0, a) + r + next.slice(b);
  fs.writeFileSync(abs, next);
  summary.files++; summary.removed += done.size;
}
console.log(JSON.stringify(summary, null, 1));
