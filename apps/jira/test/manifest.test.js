'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { describe, it } = require('node:test');

// The rules below are ones `forge lint` enforces. The linter needs the Forge CLI, which these tests
// do not install, so a manifest it would reject is caught here first. `forge lint` is still the
// authority, and docs/jira.md runs it before every deploy.

const lines = fs
  .readFileSync(path.join(__dirname, '..', 'manifest.yml'), 'utf8')
  .split('\n')
  .filter((line) => line.trim() !== '' && !line.trim().startsWith('#'));

const indent = (line) => line.length - line.trimStart().length;

// The lines nested under the first line that reads `<name>:` at the given indent.
function block(name, depth) {
  const start = lines.findIndex((line) => indent(line) === depth && line.trim() === `${name}:`);
  assert.notEqual(start, -1, `manifest.yml has no ${name}: at indent ${depth}`);
  const rest = lines.slice(start + 1);
  const end = rest.findIndex((line) => indent(line) <= depth);
  return end === -1 ? rest : rest.slice(0, end);
}

// Every module in the manifest, as { type, key }.
function modules() {
  const found = [];
  let type = null;
  for (const line of block('modules', 0)) {
    if (indent(line) === 2) type = line.trim().replace(/:$/, '');
    const key = /^ {4}- key: (\S+)$/.exec(line);
    if (key) found.push({ type, key: key[1] });
  }
  return found;
}

describe('the manifest', () => {
  it('gives every module a key no other module has, whatever its type', () => {
    const keys = modules().map((module) => module.key);
    assert.ok(keys.length >= 3, `expected the web trigger, the function and the entity property, found ${keys.join(', ')}`);
    assert.deepEqual(keys.filter((key, at) => keys.indexOf(key) !== at), []);
  });

  it('points the web trigger at a function the manifest defines', () => {
    const functions = modules().filter((module) => module.type === 'function').map((module) => module.key);
    const wanted = block('modules', 0).map((line) => /^ {6}function: (\S+)$/.exec(line)).filter(Boolean).map((found) => found[1]);
    assert.equal(wanted.length, 1);
    assert.ok(functions.includes(wanted[0]), `the web trigger calls ${wanted[0]}, and the functions are ${functions.join(', ')}`);
  });

  it('keeps the web trigger key the guide passes to forge webtrigger create', () => {
    assert.deepEqual(modules().filter((module) => module.type === 'webtrigger').map((module) => module.key), ['ticket']);
  });

  it('names each host the app may call as an address, the form Forge accepts', () => {
    const hosts = block('backend', 6).map((line) => line.trim());
    assert.deepEqual(hosts, ['- address: login.microsoftonline.com']);
  });
});
