#!/usr/bin/env node
// Conservative syntax admission. The independently reviewed fixture closure supplies semantics.
const fs = require('node:fs');
const path = require('node:path');
const args = process.argv.slice(2);
const take = name => { const i = args.indexOf(name); if (i < 0 || !args[i + 1]) throw Error(`missing ${name}`); const value = args[i + 1]; args.splice(i, 2); return value; };
const ts = require(take('--typescript'));
const tree = path.resolve(take('--tree'));
const fixture = path.resolve(tree, take('--fixture'));
const keys = take('--keys').split(',');
const visitName = take('--call');
const literal = n => ts.isStringLiteral(n) || ts.isNumericLiteral(n) || [ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword, ts.SyntaxKind.NullKeyword].includes(n.kind) || ts.isArrayLiteralExpression(n) && n.elements.every(literal) || ts.isObjectLiteralExpression(n) && n.properties.every(p => ts.isPropertyAssignment(p) && !ts.isComputedPropertyName(p.name) && literal(p.initializer));
const name = n => ts.isIdentifier(n) ? n.text : ts.isPropertyAccessExpression(n) ? `${name(n.expression)}.${n.name.text}` : '';
function eligible(file) {
  const full = path.resolve(tree, file);
  if (!full.startsWith(tree + path.sep)) return false;
  const source = ts.createSourceFile(full, fs.readFileSync(full, 'utf8'), ts.ScriptTarget.Latest, true);
  if (source.parseDiagnostics.length || source.statements.length < 2) return false;
  const [imp, ...statements] = source.statements;
  if (!ts.isImportDeclaration(imp) || !ts.isStringLiteral(imp.moduleSpecifier)) return false;
  const bindings = imp.importClause?.namedBindings;
  if (imp.importClause?.isTypeOnly || imp.importClause?.name || !bindings || !ts.isNamedImports(bindings) || bindings.elements.length !== 1 || bindings.elements[0].name.text !== 'test' || bindings.elements[0].propertyName) return false;
  const imported = path.resolve(path.dirname(full), imp.moduleSpecifier.text);
  if (imported !== fixture && imported + '.ts' !== fixture) return false;
  for (const statement of statements) {
  if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression)) return false;
  const call = statement.expression;
  if (name(call.expression) !== 'test.describe' || call.arguments.length !== 2 || !ts.isStringLiteral(call.arguments[0])) return false;
  const describe = call.arguments[1];
  if (!ts.isArrowFunction(describe) || describe.parameters.length || !ts.isBlock(describe.body)) return false;
  let count = 0;
  for (const line of describe.body.statements) {
    if (!ts.isExpressionStatement(line) || !ts.isCallExpression(line.expression)) return false;
    const c = line.expression, kind = name(c.expression);
    if (kind === 'test.use') {
      if (c.arguments.length !== 1 || !literal(c.arguments[0]) || !ts.isObjectLiteralExpression(c.arguments[0])) return false;
      if (c.arguments[0].properties.some(p => name(p.name) !== 'viewport')) return false;
      continue;
    }
    if (!['test', 'test.fixme', 'test.skip'].includes(kind) || ![2, 3].includes(c.arguments.length) || !ts.isStringLiteral(c.arguments[0])) return false;
    if (c.arguments.length === 3 && !literal(c.arguments[1])) return false;
    const body = c.arguments[c.arguments.length - 1];
    if (!ts.isArrowFunction(body) || body.parameters.length !== 1 || !ts.isBlock(body.body) || body.body.statements.length !== 1) return false;
    const binding = body.parameters[0].name;
    if (!ts.isObjectBindingPattern(binding) || binding.elements.length !== 1 || binding.elements[0].name.text !== visitName || binding.elements[0].propertyName || binding.elements[0].initializer || binding.elements[0].dotDotDotToken) return false;
    const only = body.body.statements[0];
    if (!ts.isExpressionStatement(only) || !ts.isAwaitExpression(only.expression) || !ts.isCallExpression(only.expression.expression)) return false;
    const visit = only.expression.expression;
    if (name(visit.expression) !== visitName || visit.arguments.length !== 1 || !literal(visit.arguments[0]) || !ts.isObjectLiteralExpression(visit.arguments[0])) return false;
    const properties = visit.arguments[0].properties;
    if (properties.length !== keys.length || properties.some(p => !keys.includes(name(p.name)) || !ts.isStringLiteral(p.initializer)) || new Set(properties.map(p => name(p.name))).size !== keys.length) return false;
    count++;
  }
  if (count === 0) return false;
  }
  return true;
}
const selected = [];
for (const file of args) if (eligible(file)) selected.push(file);
process.stdout.write(JSON.stringify({schema: 1, selected}) + '\n');
