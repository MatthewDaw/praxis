#!/usr/bin/env node
// wave/split_file.cjs -- mechanical MOVE-ONLY split of one oversized TS/TSX module (wave mode, 2026-12-04).
//
//   split_file.cjs ROOT FILE [--max 480] [--dirty LINES] [--dry]
//     ROOT   the mvpvu/ directory of a worktree (TypeScript is loaded from ROOT/node_modules)
//     FILE   path relative to ROOT
//     LINES  comma-separated 1-based line numbers that carry a debt finding (complexity, long function, escape ...);
//            a declaration spanning one of them is never moved, so a split never moves a suppressed finding to a new file
//
// What it does: moves whole top-level declarations that move_only.cjs calls MOVABLE (function declarations, type aliases,
// interfaces, literal enums, plain classes, `const` with an inert initializer) into one or two NEW sibling modules, named
// after the largest declaration they hold. A moved group is closed under its file-local dependencies (it never imports back
// from the file it left, so no import cycle is created). The original file imports what it still uses from the new module
// and re-exports every moved name it used to export, so its public surface is unchanged. Comments travel with their
// declaration. Prints one JSON line: {file, ok, before, after, newFiles:[{path, lines, names}], reason}.
'use strict';
const fs = require('node:fs');
const path = require('node:path');

const args = process.argv.slice(2);
const root = path.resolve(args[0]);
const rel = args[1];
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const MAX = Number(opt('--max', '480'));
const dirtyLines = new Set(String(opt('--dirty', '')).split(',').filter(Boolean).map(Number));
const DRY = args.includes('--dry');
const ts = require(path.join(root, 'node_modules/typescript'));
const K = ts.SyntaxKind;
const out = o => { console.log(JSON.stringify({ file: rel, ...o })); process.exit(0); };

const abs = path.join(root, rel);
const text = fs.readFileSync(abs, 'utf8');
const isTsx = rel.endsWith('.tsx');
const parse = (t, f) => ts.createSourceFile(f, t, ts.ScriptTarget.Latest, true, f.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
const sf = parse(text, rel);
if (sf.parseDiagnostics.length) out({ ok: false, reason: 'unparseable' });

// ---- eslint max-lines counting (skipBlankLines + skipComments): a line counts when it is non-blank and holds a token ----
const tokenRanges = new WeakMap();
function codeLines(s, from, to) {
  let cached = tokenRanges.get(s);
  if (!cached) {
    const tokens = [];
    const src = s.getFullText().split('\n');
    (function walk(n) {
      const kids = n.getChildren(s);
      if (ts.isJSDoc(n)) return;
      if (kids.length) { kids.forEach(walk); return; }
      if (n.kind === K.EndOfFileToken || (n.kind === K.JsxText && n.containsOnlyTriviaWhiteSpaces)) return;
      const a = n.getStart(s), b = n.getEnd();
      tokens.push({ a, b, first: s.getLineAndCharacterOfPosition(a).line,
        last: s.getLineAndCharacterOfPosition(Math.max(a, b - 1)).line });
    })(s);
    // ESLint skips comment-only lines, including JSDoc. Order token ranges
    // so declaration queries can stop before scanning the rest of the file.
    tokens.sort((a, b) => a.a - b.a);
    cached = { tokens, src };
    tokenRanges.set(s, cached);
  }
  const lines = new Set();
  for (const token of cached.tokens) {
    if (token.a >= to) break;
    if (token.b <= from) continue;
    for (let l = token.first; l <= token.last; l++) {
      if (cached.src[l] !== undefined && cached.src[l].trim() !== '') lines.add(l);
    }
  }
  return lines.size;
}
const before = codeLines(sf, 0, text.length);
if (before <= 500) out({ ok: false, reason: 'not oversized', before });

// ---- move_only.cjs movability (kept identical in spirit; move_only.cjs is the verifier) ----
const hasMod = (s, k) => !!s.modifiers?.some(m => m.kind === k);
const importedLocals = new Set();
for (const s of sf.statements) if (ts.isImportDeclaration(s) && s.importClause && !s.importClause.isTypeOnly) {
  const c = s.importClause, nb = c.namedBindings;
  if (c.name) importedLocals.add(c.name.text);
  if (nb && ts.isNamespaceImport(nb)) importedLocals.add(nb.name.text);
  if (nb && ts.isNamedImports(nb)) nb.elements.forEach(e => { if (!e.isTypeOnly) importedLocals.add(e.name.text); });
}
function inert(e) {
  if (!e) return true;
  switch (e.kind) {
    case K.StringLiteral: case K.NumericLiteral: case K.BigIntLiteral: case K.TrueKeyword: case K.FalseKeyword: case K.NullKeyword:
    case K.NoSubstitutionTemplateLiteral: case K.RegularExpressionLiteral: case K.ArrowFunction: case K.FunctionExpression: return true;
    case K.Identifier: return e.text === 'undefined' || importedLocals.has(e.text);
    case K.PropertyAccessExpression: return inert(e.expression);
    case K.ParenthesizedExpression: case K.AsExpression: case K.TypeAssertionExpression: case K.SatisfiesExpression: case K.NonNullExpression: return inert(e.expression);
    case K.PrefixUnaryExpression: return inert(e.operand);
    case K.TemplateExpression: return e.templateSpans.every(s => inert(s.expression));
    case K.ArrayLiteralExpression: return e.elements.every(x => inert(ts.isSpreadElement(x) ? x.expression : x));
    case K.ObjectLiteralExpression: return e.properties.every(p => {
      if (ts.isPropertyAssignment(p)) return !ts.isComputedPropertyName(p.name) && inert(p.initializer);
      if (ts.isMethodDeclaration(p) || ts.isGetAccessor(p) || ts.isSetAccessor(p)) return !ts.isComputedPropertyName(p.name);
      if (ts.isShorthandPropertyAssignment(p)) return importedLocals.has(p.name.text);
      if (ts.isSpreadAssignment(p)) return inert(p.expression);
      return false;
    });
    default: return false;
  }
}
function movable(s) {
  if (hasMod(s, K.DefaultKeyword) || hasMod(s, K.DeclareKeyword)) return false;
  if (ts.isFunctionDeclaration(s)) return !!s.name && !!s.body;
  if (ts.isTypeAliasDeclaration(s) || ts.isInterfaceDeclaration(s)) return true;
  if (ts.isEnumDeclaration(s)) return !hasMod(s, K.ConstKeyword) && s.members.every(m => !m.initializer || ts.isStringLiteral(m.initializer) || ts.isNumericLiteral(m.initializer));
  if (ts.isClassDeclaration(s)) {
    if (!s.name || s.heritageClauses?.length || s.modifiers?.some(m => m.kind === K.Decorator)) return false;
    return s.members.every(m => !(hasMod(m, K.StaticKeyword) && (ts.isClassStaticBlockDeclaration(m) || (ts.isPropertyDeclaration(m) && m.initializer))) &&
      !m.modifiers?.some(x => x.kind === K.Decorator) && !(m.name && ts.isComputedPropertyName(m.name)));
  }
  if (ts.isVariableStatement(s)) return !!(s.declarationList.flags & ts.NodeFlags.Const) && s.declarationList.declarations.every(d => ts.isIdentifier(d.name) && inert(d.initializer));
  return false;
}
const isTypeDecl = s => ts.isTypeAliasDeclaration(s) || ts.isInterfaceDeclaration(s);
function declNames(s) {
  if (ts.isVariableStatement(s)) return s.declarationList.declarations.flatMap(d => ts.isIdentifier(d.name) ? [d.name.text] : []);
  if ((ts.isFunctionDeclaration(s) || ts.isClassDeclaration(s) || ts.isEnumDeclaration(s) || isTypeDecl(s) || ts.isModuleDeclaration(s)) && s.name) return [s.name.text];
  return [];
}

// identifiers a node REFERENCES (property names, member names, JSX attribute names and declared names excluded)
function refs(node) {
  const set = new Set();
  (function walk(n) {
    if (ts.isIdentifier(n)) {
      const p = n.parent;
      const skip = (p && ((ts.isPropertyAccessExpression(p) && p.name === n) || (ts.isQualifiedName(p) && p.right === n) ||
        (ts.isPropertyAssignment(p) && p.name === n) || (ts.isPropertySignature(p) && p.name === n) || (ts.isPropertyDeclaration(p) && p.name === n) ||
        (ts.isMethodDeclaration(p) && p.name === n) || (ts.isMethodSignature(p) && p.name === n) || (ts.isJsxAttribute(p) && p.name === n) ||
        (ts.isEnumMember(p) && p.name === n) || (ts.isGetAccessor(p) && p.name === n) || (ts.isSetAccessor(p) && p.name === n) ||
        (ts.isBindingElement(p) && p.propertyName === n) || (ts.isImportSpecifier(p)) || (ts.isExportSpecifier(p) && p.propertyName === n)));
      if (!skip) set.add(n.text);
    }
    ts.forEachChild(n, walk);
  })(node);
  return set;
}

// ---- statement model ----
const stmts = sf.statements.map((s, i) => {
  const names = declNames(s);
  const start = s.getStart(sf), end = s.getEnd();
  const l0 = sf.getLineAndCharacterOfPosition(start).line + 1, l1 = sf.getLineAndCharacterOfPosition(end).line + 1;
  let dirty = false;
  for (const l of dirtyLines) if (l >= l0 && l <= l1) dirty = true;
  return { s, i, names, movable: movable(s) && names.length > 0, dirty, exported: hasMod(s, K.ExportKeyword),
    lines: codeLines(sf, start, end), refs: refs(s), isType: isTypeDecl(s) };
});
const byName = new Map();
for (const st of stmts) for (const n of st.names) byName.set(n, st);
// names exported through a local `export { x }` list or used by `export default x` stay put (isolatedModules re-export rules)
const pinned = new Set();
for (const s of sf.statements) {
  if (ts.isExportDeclaration(s) && !s.moduleSpecifier && s.exportClause && ts.isNamedExports(s.exportClause)) s.exportClause.elements.forEach(e => pinned.add((e.propertyName || e.name).text));
}
const localDeps = st => [...st.refs].filter(n => byName.has(n) && byName.get(n) !== st).map(n => byName.get(n));
function closure(st) {
  const seen = new Set([st]), stack = [st];
  while (stack.length) for (const d of localDeps(stack.pop())) if (!seen.has(d)) { seen.add(d); stack.push(d); }
  return seen;
}
const okMember = st => st.movable && !st.dirty && !st.names.some(n => pinned.has(n));

// ---- choose groups: greedy over dependency-closed clusters of clean movable declarations ----
const moved = new Set();
const groups = [];
let remaining = before;
const candidates = stmts.filter(okMember).map(st => ({ st, cl: closure(st) })).filter(c => [...c.cl].every(okMember));
// prefer roots whose closure is large but fits in a module; a root used by many remaining statements is fine (it gets imported)
candidates.sort((a, b) => sizeOf(b.cl) - sizeOf(a.cl));
function sizeOf(cl) { let n = 0; for (const x of cl) if (!moved.has(x)) n += x.lines; return n; }
let current = null;
for (let pass = 0; pass < 2 && remaining > MAX; pass++) {
  current = new Set(); let curLines = 0;
  for (const c of candidates) {
    if (remaining <= MAX) break;
    const add = [...c.cl].filter(x => !moved.has(x) && !current.has(x));
    if (!add.length) continue;
    // a cluster may not depend on something an EARLIER group took (that would import across new modules; keep it simple)
    if ([...c.cl].some(x => moved.has(x) && !current.has(x))) continue;
    const n = add.reduce((a, x) => a + x.lines, 0);
    if (curLines + n > MAX) continue;
    add.forEach(x => current.add(x)); curLines += n; remaining -= n;
  }
  if (!current.size) break;
  current.forEach(x => moved.add(x));
  groups.push(current);
}
if (remaining > MAX || !groups.length) {
  const big = Math.max(...stmts.map(s => s.lines));
  const avail = new Set(); candidates.forEach(c => c.cl.forEach(x => avail.add(x)));
  const availLines = [...avail].reduce((a, x) => a + x.lines, 0);
  const blockers = stmts.filter(s => !s.movable && s.lines > 0 && !ts.isImportDeclaration(s.s)).map(s => s.names.join('|') || ts.SyntaxKind[s.s.kind]).slice(0, 6);
  out({ ok: false, reason: `cannot reach ${MAX} by moving clean dependency-closed declarations (best ${remaining})`, before, biggest: big, movableLines: availLines, blockers });
}

// ---- naming ----
const dir = path.dirname(abs);
const base = path.basename(rel).replace(/\.(tsx?)$/, '');
const existing = new Set(fs.readdirSync(dir).map(f => f.toLowerCase()));
const relImportStyle = (() => {   // mimic the file's own relative import specifiers: with or without an extension
  for (const s of sf.statements) if (ts.isImportDeclaration(s) && s.moduleSpecifier.text.startsWith('./')) {
    const m = s.moduleSpecifier.text.match(/\.(tsx?|js)$/); return m ? m[1] : '';
  }
  return '';
})();
const taken = new Set();
function nameFor(group) {
  const items = [...group].sort((a, b) => b.lines - a.lines);
  const allTypes = items.every(x => x.isType);
  const hasJsx = items.some(x => /<[A-Za-z]/.test(x.s.getText(sf)) && isTsx);
  const ext = hasJsx ? '.tsx' : '.ts';
  const cands = allTypes ? [`${base}Types`, `${base}.types`] : [items[0].names[0], `${base}${items[0].names[0][0].toUpperCase()}${items[0].names[0].slice(1)}`, `${base}Parts`, `${base}Parts2`];
  for (const c of cands) {
    const f = c + ext;
    if (!existing.has(f.toLowerCase()) && !existing.has((c + (ext === '.ts' ? '.tsx' : '.ts')).toLowerCase()) && !taken.has(f.toLowerCase()) && c !== base) { taken.add(f.toLowerCase()); return { stem: c, ext }; }
  }
  return null;
}
const specFor = (stem, ext) => './' + stem + (relImportStyle === '' ? '' : relImportStyle === 'js' ? '.js' : ext);

// ---- import declarations of the original ----
const importDecls = sf.statements.filter(ts.isImportDeclaration);
function importsFor(usedNames) {
  const lines = [];
  for (const d of importDecls) {
    const c = d.importClause; if (!c) continue;
    const spec = d.moduleSpecifier.getText(sf);
    const tOnly = c.isTypeOnly ? 'type ' : '';
    const parts = [];
    if (c.name && usedNames.has(c.name.text)) parts.push(c.name.text);
    const nb = c.namedBindings;
    if (nb && ts.isNamespaceImport(nb) && usedNames.has(nb.name.text)) parts.push(`* as ${nb.name.text}`);
    if (nb && ts.isNamedImports(nb)) {
      const els = nb.elements.filter(e => usedNames.has(e.name.text)).map(e => e.getText(sf));
      if (els.length) parts.push(`{ ${els.join(', ')} }`);
    }
    if (!parts.length) continue;
    // `import X, * as Y` is legal; `import * as Y, { a }` is not -- split namespace imports onto their own line
    const ns = parts.filter(p => p.startsWith('* as')), rest = parts.filter(p => !p.startsWith('* as'));
    if (rest.length) lines.push(`import ${tOnly}${rest.join(', ')} from ${spec};`);
    for (const n of ns) lines.push(`import ${tOnly}${n} from ${spec};`);
  }
  return lines;
}

// ---- build new modules ----
const fullStart = st => st.i === 0 ? st.s.getStart(sf) : st.s.getFullStart();
const withExport = st => {
  const t = text.slice(fullStart(st), st.s.getEnd());
  if (st.exported) return t;
  const off = st.s.getStart(sf) - fullStart(st);
  return t.slice(0, off) + 'export ' + t.slice(off);
};
const newFiles = [];
const plan = [];
for (const g of groups) {
  const nm = nameFor(g);
  if (!nm) out({ ok: false, reason: 'no free file name', before });
  const items = [...g].sort((a, b) => a.i - b.i);
  const used = new Set(); items.forEach(x => x.refs.forEach(r => used.add(r)));
  const body = items.map(withExport).join('\n').replace(/^\n+/, '');
  const imports = importsFor(used);
  const content = (imports.length ? imports.join('\n') + '\n\n' : '') + body.trimEnd() + '\n';
  plan.push({ g: items, nm, content });
}

// ---- rewrite the original ----
const keep = stmts.filter(st => !moved.has(st));
const stillUsed = new Set(); keep.forEach(st => { if (!ts.isImportDeclaration(st.s)) st.refs.forEach(r => stillUsed.add(r)); });
// imports the moved code alone used: drop those specifiers from the original (imports unused BEFORE the split are left alone)
const usedBefore = new Set(); stmts.forEach(st => { if (!ts.isImportDeclaration(st.s)) st.refs.forEach(r => usedBefore.add(r)); });
const dropImport = n => usedBefore.has(n) && !stillUsed.has(n);
let edits = [];   // [start, end, replacement]
for (const st of stmts) if (moved.has(st)) edits.push([fullStart(st), st.s.getEnd(), '']);
for (const d of importDecls) {
  const c = d.importClause; if (!c) continue;
  const names = [];
  if (c.name) names.push(c.name.text);
  const nb = c.namedBindings;
  if (nb && ts.isNamespaceImport(nb)) names.push(nb.name.text);
  if (nb && ts.isNamedImports(nb)) nb.elements.forEach(e => names.push(e.name.text));
  if (!names.some(dropImport)) continue;
  const keepNames = new Set(names.filter(n => !dropImport(n)));
  const spec = d.moduleSpecifier.getText(sf), tOnly = c.isTypeOnly ? 'type ' : '';
  const parts = [];
  if (c.name && keepNames.has(c.name.text)) parts.push(c.name.text);
  if (nb && ts.isNamespaceImport(nb) && keepNames.has(nb.name.text)) parts.push(`* as ${nb.name.text}`);
  if (nb && ts.isNamedImports(nb)) { const els = nb.elements.filter(e => keepNames.has(e.name.text)).map(e => e.getText(sf)); if (els.length) parts.push(`{ ${els.join(', ')} }`); }
  const repl = parts.length ? `import ${tOnly}${parts.join(', ')} from ${spec};` : '';
  edits.push([d.getStart(sf), d.getEnd(), repl]);
}
const addLines = [];
for (const p of plan) {
  const spec = JSON.stringify(specFor(p.nm.stem, p.nm.ext));
  const names = p.g.flatMap(x => x.names.map(n => ({ n, type: x.isType, exported: x.exported })));
  const vals = names.filter(x => !x.type && stillUsed.has(x.n)).map(x => x.n);
  const types = names.filter(x => x.type && stillUsed.has(x.n)).map(x => x.n);
  if (vals.length) addLines.push(`import { ${vals.join(', ')} } from ${spec};`);
  if (types.length) addLines.push(`import type { ${types.join(', ')} } from ${spec};`);
  const ev = names.filter(x => x.exported && !x.type).map(x => x.n), et = names.filter(x => x.exported && x.type).map(x => x.n);
  if (ev.length) addLines.push(`export { ${ev.join(', ')} } from ${spec};`);
  if (et.length) addLines.push(`export type { ${et.join(', ')} } from ${spec};`);
}
const lastImport = importDecls.length ? importDecls[importDecls.length - 1].getEnd() : 0;
edits.push([lastImport, lastImport, (lastImport ? '\n' : '') + addLines.join('\n') + (lastImport ? '' : '\n')]);
edits.sort((a, b) => b[0] - a[0] || b[1] - a[1]);
let next = text;
for (const [a, b, r] of edits) next = next.slice(0, a) + r + next.slice(b);
next = next.replace(/\n{3,}/g, '\n\n');

const after = codeLines(parse(next, rel), 0, next.length);
const nf = plan.map(p => {
  const f = path.join(path.dirname(rel), p.nm.stem + p.nm.ext);
  return { path: f, lines: codeLines(parse(p.content, f), 0, p.content.length), names: p.g.flatMap(x => x.names) };
});
if (after > 500 || nf.some(f => f.lines > 500)) out({ ok: false, reason: `post-split sizes ${after}/${nf.map(f => f.lines)}`, before });
if (!DRY) {
  fs.writeFileSync(abs, next);
  for (let i = 0; i < plan.length; i++) fs.writeFileSync(path.join(root, nf[i].path), plan[i].content);
}
out({ ok: true, before, after, newFiles: nf });
