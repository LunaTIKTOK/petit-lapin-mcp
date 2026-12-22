import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, mkdtempSync, writeFileSync, rmSync, rmdirSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { canonical, pin, compare } from './manifest.mjs';

const fixture = name => JSON.parse(readFileSync(new URL(name, import.meta.url)));
const server = fixture('example-server.json');
const tools = fixture('example-tools.json');
const original = pin(server, tools);
const copy = () => structuredClone(tools);
const check = list => compare(original, server, list);

test('same descriptor, reordered JSON keys', () => {
  const [tool] = tools;
  const reordered = Object.fromEntries(Object.entries(tool).reverse());
  assert.equal(check([reordered]).status, 'MATCH');
  assert.equal(check([reordered]).authorized, false);
});
test('tool array ordering does not create drift', () => {
  const both = [...tools, {...tools[0], name:'second'}];
  assert.equal(pin(server, both).sha256, pin(server, both.reverse()).sha256);
});
test('same name with changed argument default is held', () => {
  const result = check(fixture('example-changed.json'));
  assert.equal(result.status, 'REVIEW_REQUIRED');
  assert.deepEqual(result.changed, ['inventory']);
  assert.equal(result.authorized, false);
});
test('description change invalidates prior review even without schema change', () => {
  const list = copy();
  list[0].description += ' (new behavior)';
  assert.deepEqual(check(list).changed, ['inventory']);
});
test('untrusted readOnlyHint cannot override change', () => {
  const list = copy();
  list[0].annotations.readOnlyHint = false;
  assert.equal(check(list).status, 'REVIEW_REQUIRED');
});
test('unknown metadata is included, not stripped', () => {
  const list = copy();
  list[0]._meta = { futureField: true };
  assert.deepEqual(check(list).changed, ['inventory']);
});
test('removed and added tools are held', () => {
  const result = check([{...tools[0],name:'replacement'}]);
  assert.deepEqual(result.added, ['replacement']);
  assert.deepEqual(result.removed, ['inventory']);
  assert.equal(result.status, 'REVIEW_REQUIRED');
});
test('same schema under new host identity or deployment is held', () => {
  for (const identity of [{...server,id:'other'}, {...server,installation:'new-build'}]) {
    const result = compare(original, identity, tools);
    assert.equal(result.identityChanged, true);
    assert.equal(result.status, 'REVIEW_REQUIRED');
  }
});
test('duplicate names fail closed', () => assert.throws(() => pin(server,[...tools,...tools])));
test('bad name or missing schema rejected', () => {
  assert.throws(() => pin(server, [{name:'bad name', inputSchema:{type:'object'}}]));
  assert.throws(() => pin(server, [{name:'valid'}]));
});
test('lock edits are detected', () => {
  const modified = structuredClone(original);
  modified.tools[0].sha256 = '0'.repeat(64);
  assert.throws(() => compare(modified,server,tools), /Corrupt/);
});
test('prototype-sensitive keys preserved as plain data', () => {
  assert.notEqual(canonical(JSON.parse('{"__proto__":{"x":1}}')), canonical({}));
  assert.equal({}.x, undefined);
});
test('non-JSON values and recursion fail closed', () => {
  assert.throws(() => canonical({x:undefined}));
  assert.throws(() => canonical({x:Infinity}));
  assert.throws(() => canonical({x:2**60}));
  const cycle = {}; cycle.self = cycle;
  assert.throws(() => canonical(cycle));
});
test('array order retained', () => assert.notEqual(canonical([1,2]),canonical([2,1])));
test('empty tool list is valid but cannot inherit a populated review', () => {
  assert.equal(pin(server, []).tools.length, 0);
  assert.equal(check([]).status, 'REVIEW_REQUIRED');
});


test('CLI exits 0 for match, 2 for drift, and 1 for malformed lock', () => {
  const dir = mkdtempSync(join(tmpdir(),'manifest-lock-test-'));
  const cwd = fileURLToPath(new URL('.', import.meta.url));
  const lockPath = join(dir,'lock.json');
  const cli = (...args) => spawnSync(process.execPath,['cli.mjs',...args],{cwd,encoding:'utf8'});
  try {
    const created = cli('pin','example-server.json','example-tools.json');
    assert.equal(created.status,0,created.stderr);
    writeFileSync(lockPath,created.stdout);
    const matched = cli('check',lockPath,'example-server.json','example-tools.json');
    assert.equal(matched.status,0,matched.stderr);
    assert.equal(JSON.parse(matched.stdout).authorized,false);
    const drift = cli('check',lockPath,'example-server.json','example-changed.json');
    assert.equal(drift.status,2);
    assert.equal(JSON.parse(drift.stdout).status,'REVIEW_REQUIRED');
    writeFileSync(lockPath,'{}');
    const malformed = cli('check',lockPath,'example-server.json','example-tools.json');
    assert.equal(malformed.status,1);
    assert.equal(malformed.stdout,'');
  } finally {
    rmSync(lockPath,{force:true});
    rmdirSync(dir);
  }
});
