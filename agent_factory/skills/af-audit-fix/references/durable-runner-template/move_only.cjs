#!/usr/bin/env node
// Mechanical verifier for MOVE-ONLY file splits (debt campaign, 2026-12-03; risk tier "move-only").
//   move_only.cjs TREE BASE CANDIDATE [TYPESCRIPT_PATH]     (TREE: a worktree/clone holding both commits; default TypeScript: TREE/mvpvu/node_modules)
// Prints one JSON document; exit 0 and tier "move-only" when EVERY non-merge first-parent commit of BASE..CANDIDATE, judged against its parent, is a pure move:
//   - the multiset of MOVABLE top-level declarations of the touched source files is identical before and after: each declaration's AST (kind, names,
//     literals, structure; comments, whitespace and the `export` modifier ignored) is the same, only the file it lives in may differ;
//       movable = function declaration, type alias, interface, enum with literal members, class without heritage/decorators/static initializers/computed
//       members, and `const` whose initializer cannot evaluate anything (literals, object/array literals of literals, arrow/function expressions);
//   - every other top-level statement (calls, `let`/`var`, evaluated initializers, `export default`, bare `import "x"`) stays in its file, unchanged and in the
//     same order; new files hold nothing but imports, export lists and movable declarations; a deleted file loses nothing but imports/export lists;
//   - import and export lines may change freely EXCEPT that a binding a file newly imports or re-exports must come from the module it was already
//     imported from somewhere in the touched files, or be a declaration this very commit moved into the module it is imported from (no silent rewiring
//     of a name to a different implementation);
//   - tests, e2e specs and docs may change; ratchet baselines may only tighten; package/config/schema/migration files never.
// Anything else is tier "browser": exit 1 and the reasons are listed. Landing a move-only chunk needs typecheck of the touched workspaces, the related unit
// tests, check:debt and overlap, and no browser gate; the final campaign gate still runs the whole safety net. Function-length splits that CHANGE code
// (a long function cut into steps) are not move-only and keep the full gate.
const fs = require('node:fs');
const path = require('node:path');
const cp = require('node:child_process');

const [treeArg, baseArg, candArg, tsArg] = process.argv.slice(2);
if (!treeArg || !baseArg || !candArg) { console.error('usage: move_only.cjs TREE BASE CANDIDATE [TYPESCRIPT_PATH]'); process.exit(2); }
const tree = fs.realpathSync(treeArg);
let ts;
try { ts = require(tsArg || path.join(tree, 'mvpvu/node_modules/typescript')); } catch (e) { console.error('typescript not found: ' + e.message); process.exit(2); }
const K = ts.SyntaxKind;
const git = (...a) => cp.execFileSync('git', ['-C', tree, ...a], { maxBuffer: 256 * 1024 * 1024 }).toString();

const TEST_FILE = /\.(test|spec|itest)\.[cm]?[jt]sx?$|\/(__tests__|tests?|testing)\/|^mvpvu\/e2e\//;
const CODE_FILE = /\.[cm]?[jt]sx?$/;
const DOC_FILE = /^mvpvu\/(docs\/.*|.*\.md)$/;
const RATCHET = /^mvpvu\/debt\/(duplication-baseline|dead-code-baseline|eslint-suppressions|ts-strictness-baseline)\.json$/;
// lint configuration rewritten by every branch (campaign RATCHET_FILES); check:debt, a mandatory move-only gate, judges them
const LINT_CONFIG = /^mvpvu\/(eslint\.debt\.config\.js|debt\/(eslint-plugin-debt|restricted-imports)\.js|debt\/vocabulary-baseline\.json)$/;
const FORBIDDEN = /apps\/api\/(migrations|drizzle|db)\/|apps\/api\/src\/(migration\/|migrations|db\/schema)|(^|\/)(package(-lock)?\.json|knip\.json|tsconfig[^/]*\.json)$|\.sql$/;

function tightening(b, c) {
  if (typeof b === 'number' && typeof c === 'number') return c <= b;
  if (b && c && typeof b === 'object' && typeof c === 'object' && !Array.isArray(b) && !Array.isArray(c)) return Object.keys(c).every(k => k in b && tightening(b[k], c[k]));
  return JSON.stringify(b) === JSON.stringify(c);
}
// A split moves findings between files (new keys), so key-by-key tightening is wrong here: totals may only go down.
function ratchetOk(f, b, c) {
  const sumRules = o => { const t = {}; for (const rules of Object.values(o || {})) for (const [r, v] of Object.entries(rules || {})) t[r] = (t[r] || 0) + (typeof v === 'object' ? (v.count ?? 1) : v); return t; };
  if (/duplication-baseline/.test(f)) return ['clones', 'duplicatedLines'].every(k => (c.totals?.[k] ?? 0) <= (b.totals?.[k] ?? 0));
  if (/eslint-suppressions/.test(f)) { const tb = sumRules(b), tc = sumRules(c); return Object.keys(tc).every(r => tc[r] <= (tb[r] || 0)); }
  if (/dead-code-baseline/.test(f)) return typeof c.total === 'number' ? c.total <= b.total : tightening(b, c);
  return tightening(b, c);
}
function parse(f, text) {
  const s = ts.createSourceFile(f, text, ts.ScriptTarget.Latest, true, /\.tsx$|\.jsx$/.test(f) ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  if (s.parseDiagnostics.length) throw Error('unparseable source: ' + f);
  if (!ts.isExternalModule(s)) throw Error('global script scope: ' + f);
  return s;
}
const hasMod = (s, kind) => !!s.modifiers?.some(m => m.kind === kind);

// canonical AST text: structure + every token that carries meaning, never trivia or the leading `export`
function ser(n) {
  let out = ts.SyntaxKind[n.kind];
  if (typeof n.text === 'string') out += ':' + JSON.stringify(n.text);
  if (n.rawText !== undefined) out += ':raw' + JSON.stringify(n.rawText);
  if (n.operator !== undefined) out += '#op' + n.operator;
  if (n.keywordToken !== undefined) out += '#kw' + n.keywordToken;
  if (n.kind === K.VariableDeclarationList) out += '#fl' + (n.flags & (ts.NodeFlags.Const | ts.NodeFlags.Let));
  if (n.kind === K.ImportSpecifier || n.kind === K.ExportSpecifier || n.kind === K.ImportClause) out += '#to' + !!n.isTypeOnly;
  const kids = [];
  ts.forEachChild(n, c => { kids.push(ser(c)); });
  return kids.length ? out + '(' + kids.join(',') + ')' : out;
}
function declSig(s) {
  const kids = [];
  ts.forEachChild(s, c => { if (c.kind !== K.ExportKeyword) kids.push(ser(c)); });
  return ts.SyntaxKind[s.kind] + '(' + kids.join(',') + ')';
}
// an initializer that evaluates nothing with a side effect at module load: literals, functions, and READS of bindings this very file imports (a spread or a
// property of an imported value). The new module imports the same names from the same modules (checked below), so no new cycle or order dependence appears.
// A call, `new`, a read of a module-local name or any other identifier is not inert.
function inert(e, imp) {
  if (!e) return true;
  switch (e.kind) {
    case K.StringLiteral: case K.NumericLiteral: case K.BigIntLiteral: case K.TrueKeyword: case K.FalseKeyword: case K.NullKeyword:
    case K.NoSubstitutionTemplateLiteral: case K.RegularExpressionLiteral: case K.ArrowFunction: case K.FunctionExpression: return true;
    case K.Identifier: return e.text === 'undefined' || !!imp?.has(e.text);
    case K.PropertyAccessExpression: return inert(e.expression, imp);
    case K.ParenthesizedExpression: case K.AsExpression: case K.TypeAssertionExpression: case K.SatisfiesExpression: case K.NonNullExpression: return inert(e.expression, imp);
    case K.PrefixUnaryExpression: return inert(e.operand, imp);
    case K.TemplateExpression: return e.templateSpans.every(s => inert(s.expression, imp));
    case K.ArrayLiteralExpression: return e.elements.every(x => inert(ts.isSpreadElement(x) ? x.expression : x, imp));
    case K.ObjectLiteralExpression: return e.properties.every(p => {
      if (ts.isPropertyAssignment(p)) return !ts.isComputedPropertyName(p.name) && inert(p.initializer, imp);
      if (ts.isMethodDeclaration(p) || ts.isGetAccessor(p) || ts.isSetAccessor(p)) return !ts.isComputedPropertyName(p.name);
      if (ts.isShorthandPropertyAssignment(p)) return !!imp?.has(p.name.text);
      if (ts.isSpreadAssignment(p)) return inert(p.expression, imp);
      return false;
    });
    default: return false;
  }
}
function movable(s, imp) {
  if (hasMod(s, K.DefaultKeyword) || hasMod(s, K.DeclareKeyword)) return false;
  if (ts.isFunctionDeclaration(s)) return !!s.name && !!s.body;
  if (ts.isTypeAliasDeclaration(s) || ts.isInterfaceDeclaration(s)) return true;
  if (ts.isEnumDeclaration(s)) return s.members.every(m => !m.initializer || ts.isStringLiteral(m.initializer) || ts.isNumericLiteral(m.initializer));
  if (ts.isClassDeclaration(s)) {
    if (!s.name || s.heritageClauses?.length || s.modifiers?.some(m => m.kind === K.Decorator)) return false;
    return s.members.every(m => !(hasMod(m, K.StaticKeyword) && (ts.isClassStaticBlockDeclaration(m) || (ts.isPropertyDeclaration(m) && m.initializer))) &&
      !m.modifiers?.some(x => x.kind === K.Decorator) && !(m.name && ts.isComputedPropertyName(m.name)));
  }
  if (ts.isVariableStatement(s)) return !!(s.declarationList.flags & ts.NodeFlags.Const) && s.declarationList.declarations.every(d => ts.isIdentifier(d.name) && inert(d.initializer, imp));
  return false;
}
const declNames = s => ts.isVariableStatement(s) ? s.declarationList.declarations.map(d => d.name.text) : [s.name.text];

const modKey = (file, spec) => {
  if (!spec.startsWith('.')) return spec;
  return path.posix.normalize(path.posix.join(path.posix.dirname(file), spec)).replace(/\.(tsx?|jsx?|mjs|cjs)$/, '').replace(/\/index$/, '');
};
const fileKey = f => f.replace(/\.(tsx?|jsx?|mjs|cjs)$/, '').replace(/\/index$/, '');

// per-file model: movable decls, fixed statements (text, in order), import bindings, re-export bindings
function model(f, text) {
  const sf = parse(f, text);
  const m = { decls: [], fixed: [], imports: new Set(), reexports: new Set(), starFrom: new Set(), exports: new Set() };
  const imp = new Set();   // local names this file imports (value reads of these are inert)
  for (const s of sf.statements) if (ts.isImportDeclaration(s) && s.importClause && !s.importClause.isTypeOnly) {
    const c = s.importClause, nb = c.namedBindings;
    if (c.name) imp.add(c.name.text);
    if (nb && ts.isNamespaceImport(nb)) imp.add(nb.name.text);
    if (nb && ts.isNamedImports(nb)) nb.elements.forEach(e => imp.add(e.name.text));
  }
  for (const s of sf.statements) {
    if (hasMod(s, K.ExportKeyword)) {   // the public surface of the file: every name another module can import from it
      if (hasMod(s, K.DefaultKeyword)) m.exports.add('default');
      else if (ts.isVariableStatement(s)) s.declarationList.declarations.forEach(d => ts.isIdentifier(d.name) && m.exports.add(d.name.text));
      else if (s.name) m.exports.add(s.name.text);
    }
    if (ts.isExportAssignment(s)) m.exports.add('default');
    if (ts.isExportDeclaration(s) && s.exportClause && ts.isNamedExports(s.exportClause)) s.exportClause.elements.forEach(e => m.exports.add(e.name.text));
    if (ts.isImportDeclaration(s)) {
      if (!s.importClause) { m.fixed.push('bare:' + s.getText(sf)); continue; }
      const c = s.importClause, from = modKey(f, s.moduleSpecifier.text);
      if (c.name) m.imports.add(`${from}|default|${c.name.text}`);
      const nb = c.namedBindings;
      if (nb && ts.isNamespaceImport(nb)) m.imports.add(`${from}|*|${nb.name.text}`);
      if (nb && ts.isNamedImports(nb)) nb.elements.forEach(e => m.imports.add(`${from}|${(e.propertyName || e.name).text}|${e.name.text}`));
    } else if (ts.isExportDeclaration(s)) {
      if (s.moduleSpecifier) {
        const from = modKey(f, s.moduleSpecifier.text);
        if (!s.exportClause) m.starFrom.add(from);
        else if (ts.isNamedExports(s.exportClause)) s.exportClause.elements.forEach(e => m.reexports.add(`${from}|${(e.propertyName || e.name).text}|${e.name.text}`));
        else m.starFrom.add(from + '|ns');
      }
    } else if (ts.isImportEqualsDeclaration(s) || ts.isExportAssignment(s)) {
      m.fixed.push(s.getText(sf));
    } else if (movable(s, imp)) {
      m.decls.push({ sig: declSig(s), names: declNames(s), line: sf.getLineAndCharacterOfPosition(s.getStart(sf)).line + 1 });
    } else {
      m.fixed.push(s.getText(sf));
    }
  }
  return m;
}

const reasons = [], files = [];
let moved = 0, commitsChecked = 0;
const bad = m => reasons.push(m);

function commitDelta(parent, commit) {
  const rows = git('diff', '--name-status', '--no-renames', parent, commit).split('\n').filter(Boolean).map(l => l.split('\t'));
  const baseM = new Map(), candM = new Map();
  for (const [status, f] of rows) {
    const rec = { file: f, status, class: '' }; files.push(rec);
    if (FORBIDDEN.test(f)) { bad(`${f}: dependency, config, schema or migration files are never move-only`); rec.class = 'forbidden'; continue; }
    if (TEST_FILE.test(f) || DOC_FILE.test(f)) { rec.class = 'test-or-doc'; continue; }
    if (LINT_CONFIG.test(f)) { rec.class = 'lint-config'; continue; }
    if (RATCHET.test(f)) {
      rec.class = 'ratchet';
      if (status !== 'M') { bad(`${f}: ratchet file ${status}`); continue; }
      try { if (!ratchetOk(f, JSON.parse(git('show', parent + ':' + f)), JSON.parse(git('show', commit + ':' + f)))) bad(`${f}: ratchet total loosened`); } catch (e) { bad(`${f}: ratchet unreadable`); }
      continue;
    }
    if (/^mvpvu\/(apps|packages)\//.test(f) && CODE_FILE.test(f)) {
      rec.class = 'source';
      try {
        if (status !== 'A') baseM.set(f, model(f, git('show', parent + ':' + f)));
        if (status !== 'D') candM.set(f, model(f, git('show', commit + ':' + f)));
      } catch (e) { bad(e.message); }
      continue;
    }
    bad(`${f}: ${status === 'A' ? 'a non-source file was added' : 'a file outside the checkable kinds changed'}`);
  }
  // 1. movable declarations: same multiset before and after
  const bag = new Map();
  const add = (m, key, d, f, sign) => { const e = m.get(key) || { n: 0, base: [], cand: [] }; e.n += sign; (sign > 0 ? e.base : e.cand).push(f); m.set(key, e); };
  for (const [f, m] of baseM) for (const d of m.decls) add(bag, d.sig, d, f, 1);
  for (const [f, m] of candM) for (const d of m.decls) add(bag, d.sig, d, f, -1);
  const movedNamesByFile = new Map();   // cand file key -> names of declarations that arrived there from another file
  for (const [sig, e] of bag) {
    if (e.n !== 0) { bad(`a declaration was added, removed or rewritten (${sig.slice(0, 90).replace(/\s+/g, ' ')}…)`); continue; }
    for (const cf of e.cand) if (!e.base.includes(cf)) {
      moved++;
      const names = [...candM.get(cf).decls].find(d => d.sig === sig).names;
      const k = fileKey(cf); const s = movedNamesByFile.get(k) || new Set(); names.forEach(n => s.add(n)); movedNamesByFile.set(k, s);
    }
  }
  // 2. fixed statements: unchanged and in order, per file; new files hold none
  for (const [f, cm] of candM) {
    const bm = baseM.get(f);
    if (!bm) { if (cm.fixed.length) bad(`${f}: a new file may hold only imports, export lists and moved declarations (found ${cm.fixed.length} other statement(s))`); continue; }
    if (JSON.stringify(bm.fixed) !== JSON.stringify(cm.fixed)) bad(`${f}: a non-movable statement (call, let/var, evaluated initializer, default export, bare import) changed, moved or was reordered`);
  }
  for (const [f, bm] of baseM) if (!candM.has(f) && bm.fixed.length) bad(`${f}: deleted but held ${bm.fixed.length} non-movable statement(s)`);
  // 2b. the public surface of every surviving file is unchanged: each name the base file exported is still exported by it (a moved declaration is re-exported)
  for (const [f, bm] of baseM) {
    const cm = candM.get(f);
    if (!cm) { if (bm.exports.size) bad(`${f}: deleted but exported ${[...bm.exports].slice(0, 3).join(', ')}`); continue; }
    const covered = n => [...cm.starFrom].some(from => movedNamesByFile.get(from.replace(/\|ns$/, ''))?.has(n));
    const lost = [...bm.exports].filter(n => !cm.exports.has(n) && !covered(n));
    if (lost.length) bad(`${f}: no longer exports ${lost.slice(0, 5).join(', ')}${lost.length > 5 ? ` (+${lost.length - 5})` : ''}: other modules import them from here (re-export the moved declarations)`);
  }
  // 3. imports and re-exports: nothing is rewired to a different implementation
  const baseImports = new Set(), baseRe = new Set();
  for (const m of baseM.values()) { m.imports.forEach(x => baseImports.add(x)); m.reexports.forEach(x => baseRe.add(x)); }
  const newModules = new Set([...candM.keys()].filter(f => !baseM.has(f)).map(fileKey));
  const arrives = (from, name) => movedNamesByFile.get(from)?.has(name);
  for (const [f, cm] of candM) {
    for (const key of cm.imports) {
      const [from, name] = key.split('|');
      if (baseImports.has(key)) continue;
      if (name === '*' ? newModules.has(from) : arrives(from, name)) continue;
      bad(`${f}: imports ${name} from ${from}, which is neither an unchanged import nor a declaration this commit moved there`);
    }
    for (const key of cm.reexports) {
      const [from, name] = key.split('|');
      if (!baseRe.has(key) && !arrives(from, name)) bad(`${f}: re-exports ${name} from ${from}, which is neither unchanged nor a declaration this commit moved there`);
    }
    for (const from of cm.starFrom) {
      const wasStar = [...baseM.values()].some(m => m.starFrom.has(from));
      if (!wasStar && !newModules.has(from.replace(/\|ns$/, ''))) bad(`${f}: new \`export * from ${from}\` of an existing module`);
    }
  }
}

try {
  const base = git('rev-parse', '--verify', baseArg + '^{commit}').trim(), cand = git('rev-parse', '--verify', candArg + '^{commit}').trim();
  const commits = git('rev-list', '--first-parent', '--no-merges', '--reverse', `${base}..${cand}`).split('\n').filter(Boolean);
  if (!commits.length) bad('no branch commits between base and candidate');
  for (const c of commits) { commitsChecked++; commitDelta(git('rev-parse', c + '^').trim(), c); }
  if (!reasons.length && moved === 0) bad('no declaration moved to a different file: not a split');
  const tier = reasons.length === 0 ? 'move-only' : 'browser';
  process.stdout.write(JSON.stringify({ schema: 1, tier, base, candidate: cand, commits: commitsChecked, files_changed: files.length, moved_declarations: moved,
    reasons: reasons.slice(0, 40), files: files.slice(0, 400),
    next: tier === 'move-only' ? 'browser gate may be recorded as not applicable (tier move-only) once typecheck, related unit tests, check:debt and overlap pass; the final gate still runs everything' : 'keep the browser gate' }, null, 2) + '\n');
  process.exitCode = tier === 'move-only' ? 0 : 1;
} catch (e) { process.stdout.write(JSON.stringify({ schema: 1, tier: 'browser', reasons: ['move-only check could not be computed: ' + e.message] }) + '\n'); process.exitCode = 1; }
