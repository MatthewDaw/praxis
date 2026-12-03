#!/usr/bin/env node
// Mechanical risk tier of a cleanup chunk (debt campaign, 2026-12-03).
//   risk_tier.cjs TREE BASE CANDIDATE [TYPESCRIPT_PATH]     (TREE: any worktree/clone holding both commits; default TypeScript: TREE/mvpvu/node_modules)
// Prints one JSON document. Exit 0 and tier "static-only" when EVERY non-merge first-parent commit of BASE..CANDIDATE only
//   - deletes whole source files / test files / docs,
//   - adds or edits test files, e2e specs and docs,
//   - tightens the ratchet baselines (numbers only go down, keys only disappear),
//   - and in every other source file leaves each surviving top-level statement byte-identical except that an `export` modifier may be
//     removed, an import / `export { a, b }` list may lose names, and whole top-level declarations (function, class without static
//     initializers or decorators, type, interface, enum, const/let with a side-effect-free initializer) and import statements may disappear.
// Anything else -- a changed statement body, an added statement, a removed evaluated initializer, a removed bare/side-effect import or
// `export ... from`, `export default`, a dependency or config change, a non-test file added, a deleted stylesheet or asset -- is tier
// "browser": exit 1, and the reasons are listed. The driver records the tier per chunk in cleanup-ledger.jsonl; a chunk of tier "browser"
// keeps the full browser gate, a "static-only" chunk lands behind knip + typecheck + related unit tests + ratchets + blind verification.
const fs = require('node:fs');
const path = require('node:path');
const cp = require('node:child_process');

const [treeArg, baseArg, candArg, tsArg] = process.argv.slice(2);
if (!treeArg || !baseArg || !candArg) { console.error('usage: risk_tier.cjs TREE BASE CANDIDATE [TYPESCRIPT_PATH]'); process.exit(2); }
const tree = fs.realpathSync(treeArg);
let ts;
try { ts = require(tsArg || path.join(tree, 'mvpvu/node_modules/typescript')); } catch (e) { console.error('typescript not found: ' + e.message); process.exit(2); }
const git = (...a) => cp.execFileSync('git', ['-C', tree, ...a], { maxBuffer: 256 * 1024 * 1024 }).toString();
const reasons = [], files = [], removed = [];
let deletedLines = 0, addedLines = 0;
const bad = (m) => reasons.push(m);

const TEST_FILE = /\.(test|spec|itest)\.[cm]?[jt]sx?$|\/(__tests__|tests?|testing)\/|^mvpvu\/e2e\//;
const CODE_FILE = /\.[cm]?[jt]sx?$/;
const DOC_FILE = /^mvpvu\/(docs\/.*|.*\.md)$/;
const RATCHET = /^mvpvu\/debt\/(duplication-baseline|dead-code-baseline|eslint-suppressions|ts-strictness-baseline)\.json$/;
const FORBIDDEN = /apps\/api\/(migrations|drizzle|db)\/|apps\/api\/src\/(migration\/|migrations|db\/schema)|(^|\/)(package(-lock)?\.json|knip\.json|tsconfig[^/]*\.json)$|\.sql$/;

function tightening(b, c) {
  if (typeof b === 'number' && typeof c === 'number') return c <= b;
  if (b && c && typeof b === 'object' && typeof c === 'object' && !Array.isArray(b) && !Array.isArray(c)) return Object.keys(c).every(k => k in b && tightening(b[k], c[k]));
  return JSON.stringify(b) === JSON.stringify(c);
}
function parse(f, text) {
  const s = ts.createSourceFile(f, text, ts.ScriptTarget.Latest, true, /\.tsx$|\.jsx$/.test(f) ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  if (s.parseDiagnostics.length) throw Error('unparseable source: ' + f);
  if (!ts.isExternalModule(s)) throw Error('global script scope: ' + f);
  return s;
}
const K = ts.SyntaxKind;
const hasMod = (s, kind) => !!s.modifiers?.some(m => m.kind === kind);
const exported = s => hasMod(s, K.ExportKeyword) && !hasMod(s, K.DefaultKeyword);
function norm(s, sf) {                       // statement text without leading trivia and without a plain `export` modifier
  let t = s.getText(sf);
  if (exported(s)) t = t.replace(/^(?:@[^\n]*\n\s*)*export\s+/, '');
  return t;
}
// zod schema builders (z.object({...}).min(1)...) are side-effect free; `.openapi(...)`, `.parse` and anything else is not on the list.
const ZOD = new Set(['object', 'strictObject', 'looseObject', 'string', 'number', 'boolean', 'bigint', 'date', 'array', 'tuple', 'record', 'enum', 'nativeEnum', 'literal',
  'union', 'discriminatedUnion', 'intersection', 'optional', 'nullable', 'nullish', 'unknown', 'any', 'never', 'null', 'undefined', 'uuid', 'email', 'url', 'int', 'min', 'max',
  'length', 'positive', 'negative', 'nonnegative', 'nonempty', 'trim', 'default', 'describe', 'extend', 'merge', 'pick', 'omit', 'partial', 'strict', 'passthrough', 'lazy',
  'refine', 'transform', 'coerce', 'iso', 'datetime', 'regex']);
function zodChain(e) {
  if (!ts.isCallExpression(e) || !ts.isPropertyAccessExpression(e.expression) || !ZOD.has(e.expression.name.text)) return false;
  if (!e.arguments.every(a => pure(a))) return false;
  const obj = e.expression.expression;
  return (ts.isIdentifier(obj) && obj.text === 'z') || (ts.isPropertyAccessExpression(obj) && ts.isIdentifier(obj.expression) && obj.expression.text === 'z') || zodChain(obj);
}
function pure(e) {
  if (!e) return true;
  switch (e.kind) {
    case K.StringLiteral: case K.NumericLiteral: case K.BigIntLiteral: case K.TrueKeyword: case K.FalseKeyword: case K.NullKeyword:
    case K.NoSubstitutionTemplateLiteral: case K.RegularExpressionLiteral: case K.Identifier: case K.ArrowFunction: case K.FunctionExpression:
    case K.ThisKeyword: return true;
    case K.TemplateExpression: return e.templateSpans.every(s => pure(s.expression));
    case K.ParenthesizedExpression: case K.AsExpression: case K.TypeAssertionExpression: case K.SatisfiesExpression: case K.NonNullExpression: return pure(e.expression);
    case K.PrefixUnaryExpression: return pure(e.operand);
    case K.ArrayLiteralExpression: return e.elements.every(x => !ts.isSpreadElement(x) && pure(x));
    case K.ObjectLiteralExpression: return e.properties.every(p => {
      if (ts.isPropertyAssignment(p)) return (!ts.isComputedPropertyName(p.name) || pure(p.name.expression)) && pure(p.initializer);
      if (ts.isShorthandPropertyAssignment(p) || ts.isMethodDeclaration(p) || ts.isGetAccessor(p) || ts.isSetAccessor(p)) return !p.name || !ts.isComputedPropertyName(p.name);
      return false;
    });
    case K.PropertyAccessExpression: return pure(e.expression);
    case K.CallExpression: return zodChain(e);
    default: return false;
  }
}
function deletable(s) {                       // a whole top-level statement that may disappear without changing what runs
  if (hasMod(s, K.DefaultKeyword) || hasMod(s, K.DeclareKeyword)) return false;
  if (ts.isImportDeclaration(s)) return !!s.importClause;     // a bare `import "x"` is a side effect
  if (ts.isFunctionDeclaration(s)) return !!s.name && !!s.body;
  if (ts.isTypeAliasDeclaration(s) || ts.isInterfaceDeclaration(s) || ts.isEnumDeclaration(s)) return true;
  if (ts.isClassDeclaration(s)) {
    if (!s.name || s.modifiers?.some(m => m.kind === K.Decorator)) return false;
    if (s.heritageClauses?.some(h => h.types.some(t => !pure(t.expression)))) return false;
    return s.members.every(m => !(hasMod(m, K.StaticKeyword) && (ts.isClassStaticBlockDeclaration(m) || (ts.isPropertyDeclaration(m) && m.initializer))) &&
      !(m.modifiers?.some(x => x.kind === K.Decorator)) && !(m.name && ts.isComputedPropertyName(m.name)));
  }
  if (ts.isVariableStatement(s)) return s.declarationList.declarations.every(d => ts.isIdentifier(d.name) && pure(d.initializer));
  return false;
}
const names = (clause) => {
  const out = new Set();
  if (!clause) return out;
  if (clause.name) out.add('default:' + clause.name.text);
  const nb = clause.namedBindings;
  if (nb && ts.isNamespaceImport(nb)) out.add('ns:' + nb.name.text);
  if (nb && ts.isNamedImports(nb)) nb.elements.forEach(e => out.add((e.isTypeOnly ? 'type ' : '') + (e.propertyName ? e.propertyName.text + ' as ' : '') + e.name.text));
  return out;
};
const subset = (a, b) => [...a].every(x => b.has(x));
function compat(bs, cs, bsf, csf) {           // is candidate statement cs a permitted reduction of base statement bs?
  if (norm(bs, bsf) === norm(cs, csf) && (exported(cs) ? exported(bs) : true)) return true;
  if (ts.isImportDeclaration(bs) && ts.isImportDeclaration(cs) && bs.importClause && cs.importClause && bs.moduleSpecifier.getText(bsf) === cs.moduleSpecifier.getText(csf))
    return !!bs.importClause.isTypeOnly === !!cs.importClause.isTypeOnly && names(cs.importClause).size > 0 && subset(names(cs.importClause), names(bs.importClause));
  if (ts.isExportDeclaration(bs) && ts.isExportDeclaration(cs) && !bs.moduleSpecifier && !cs.moduleSpecifier && bs.exportClause && cs.exportClause &&
      ts.isNamedExports(bs.exportClause) && ts.isNamedExports(cs.exportClause) && !!bs.isTypeOnly === !!cs.isTypeOnly) {
    const f = d => new Set(d.exportClause.elements.map(e => e.getText(d.getSourceFile())));
    return cs.exportClause.elements.length > 0 && subset(f(cs), f(bs));
  }
  return false;
}
function sourceDelta(f, b, c) {
  let bs, cs;
  try { bs = parse(f, b); cs = parse(f, c); } catch (e) { bad(e.message); return; }
  let j = 0, drops = 0;
  for (const s of bs.statements) {
    if (j < cs.statements.length && compat(s, cs.statements[j], bs, cs)) { j++; continue; }
    if (!deletable(s)) { bad(`${f}:${bs.getLineAndCharacterOfPosition(s.getStart(bs)).line + 1}: a surviving or removed statement changes runtime code (${ts.SyntaxKind[s.kind]})`); return; }
    drops++;
    const nm = ts.isVariableStatement(s) ? s.declarationList.declarations.map(d => d.name.getText(bs)).join(',') : (s.name ? s.name.getText(bs) : ts.SyntaxKind[s.kind]);
    removed.push({ file: f, name: nm, kind: ts.SyntaxKind[s.kind], exported: exported(s), line: bs.getLineAndCharacterOfPosition(s.getStart(bs)).line + 1 });
  }
  if (j !== cs.statements.length) bad(`${f}: statements were added or rewritten`);
}

function commitDelta(parent, commit) {
  const rows = git('diff', '--name-status', '--no-renames', parent, commit).split('\n').filter(Boolean).map(l => l.split('\t'));
  const nums = git('diff', '--numstat', '--no-renames', parent, commit).split('\n').filter(Boolean);
  for (const n of nums) { const [a, d] = n.split('\t'); if (/^\d+$/.test(a)) addedLines += +a; if (/^\d+$/.test(d)) deletedLines += +d; }
  for (const [status, f] of rows) {
    const rec = { file: f, status, class: '' };
    files.push(rec);
    if (FORBIDDEN.test(f)) { bad(`${f}: dependency, config, schema or migration files are never static-only`); rec.class = 'forbidden'; continue; }
    if (TEST_FILE.test(f) || DOC_FILE.test(f)) { rec.class = 'test-or-doc'; continue; }
    if (RATCHET.test(f)) {
      rec.class = 'ratchet';
      if (status !== 'M') { bad(`${f}: ratchet file ${status}`); continue; }
      try { if (!tightening(JSON.parse(git('show', parent + ':' + f)), JSON.parse(git('show', commit + ':' + f)))) bad(`${f}: ratchet loosened or changed shape`); } catch (e) { bad(`${f}: ratchet unreadable`); }
      continue;
    }
    if (status === 'D') { if (CODE_FILE.test(f)) rec.class = 'deleted-file'; else bad(`${f}: only code files may be deleted without the browser gate`); continue; }
    if (status === 'M' && /^mvpvu\/(apps|packages)\//.test(f) && CODE_FILE.test(f)) { rec.class = 'source-delta'; sourceDelta(f, git('show', parent + ':' + f), git('show', commit + ':' + f)); continue; }
    bad(`${f}: ${status === 'A' ? 'a non-test file was added' : 'a file outside the statically checkable kinds changed'}`);
  }
}

try {
  const base = git('rev-parse', '--verify', baseArg + '^{commit}').trim(), cand = git('rev-parse', '--verify', candArg + '^{commit}').trim();
  const commits = git('rev-list', '--first-parent', '--no-merges', '--reverse', `${base}..${cand}`).split('\n').filter(Boolean);
  if (!commits.length) bad('no branch commits between base and candidate');
  for (const c of commits) { const p = git('rev-parse', c + '^').trim(); commitDelta(p, c); }
  const tier = reasons.length === 0 ? 'static-only' : 'browser';
  process.stdout.write(JSON.stringify({ schema: 1, tier, base, candidate: cand, commits: commits.length, files_changed: files.length, deleted_lines: deletedLines, added_lines: addedLines,
    removed_declarations: removed.length, removed, reasons: reasons.slice(0, 40), files: files.slice(0, 400),
    next: tier === 'static-only' ? 'browser gate may be recorded as not applicable (tier static-only) once knip, typecheck, related unit tests, ratchets, overlap and blind verification pass; the final gate still runs everything' : 'keep the browser gate' }, null, 2) + '\n');
  process.exitCode = tier === 'static-only' ? 0 : 1;
} catch (e) { process.stdout.write(JSON.stringify({ schema: 1, tier: 'browser', reasons: ['risk tier could not be computed: ' + e.message] }) + '\n'); process.exitCode = 1; }
